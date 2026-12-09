"""RUDP: niezawodny transfer snapshotu przez UDP (chunki + ACK per chunk + Selective Repeat).

Sterowanie oknem (env STONX_CC):
  fixed:N  - stałe okno N chunków (wariant B)
  aimd:N   - AIMD stratowe, start N (wariant C, zachowanie zbliżone do TCP Reno)
  daimd:N  - AIMD opóźnieniowe, start N (wariant C'): spadek x beta, gdy RTT rośnie
             powyżej min_rtt*(1+alpha)+floor; losowe straty (fast retx) nie zmniejszają okna.
"""
import csv
import os
import socket
import threading
import time
from pathlib import Path

import hmac as _hmac
import secrets

import protocol


def _env_f(name, default):
    return float(os.environ.get(name, default))


MAX_W = _env_f("STONX_CC_MAXW", 256)   # > BDP+kolejka w testach (10 Mb/s x 100 ms ~ 105 chunków)


class FixedWindow:
    kind = "fixed"

    def __init__(self, size=16):
        self.size = size
        self.cwnd = float(size)
        self.lock = threading.Lock()

    def window(self):
        return self.size

    def on_ack(self, rtt=None):
        pass

    def on_loss(self, reason):
        pass


class AIMD:
    kind = "aimd"

    def __init__(self, init=4.0, min_w=1.0, max_w=MAX_W, beta=0.5):
        self.cwnd, self.min_w, self.max_w, self.beta = init, min_w, max_w, beta
        self.lock = threading.Lock()

    def window(self):
        return max(1, int(self.cwnd))

    def on_ack(self, rtt=None):             # +1 chunk na RTT
        self.cwnd = min(self.max_w, self.cwnd + 1.0 / self.cwnd)

    def on_loss(self, reason):              # x beta
        self.cwnd = max(self.min_w, self.cwnd * self.beta)


class DelayAIMD(AIMD):
    """AIMD z sygnałem przeciążenia z opóźnienia (w duchu TCP Vegas / LEDBAT).

    Kolejka w wąskim gardle zwiększa RTT zanim pojawią się straty, więc reagując na
    wzrost RTT nadajnik nie zapełnia bufora i nie podbija opóźnień innego ruchu.
    """
    kind = "daimd"

    def __init__(self, init=4.0, alpha=None, beta=None, floor_ms=None, **kw):
        super().__init__(init=init, beta=_env_f("STONX_DAIMD_BETA", 0.7) if beta is None else beta, **kw)
        self.alpha = _env_f("STONX_DAIMD_ALPHA", 0.5) if alpha is None else alpha
        self.floor = (_env_f("STONX_DAIMD_FLOOR_MS", 2.0) if floor_ms is None else floor_ms) / 1000.0
        self.min_rtt = None
        self.last_cut = 0.0

    def on_ack(self, rtt=None):
        if rtt is not None:
            self.min_rtt = rtt if self.min_rtt is None else min(self.min_rtt, rtt)
            target = self.min_rtt * (1 + self.alpha) + self.floor
            now = time.monotonic()
            if rtt > target:
                if now - self.last_cut >= rtt:      # max jedno cięcie na RTT
                    self.cwnd = max(self.min_w, self.cwnd * self.beta)
                    self.last_cut = now
                return
        super().on_ack(rtt)

    def on_loss(self, reason):
        if reason == "timeout":             # tylko poważna utrata (brak ACK w RTO)
            super().on_loss(reason)


CC_SPEC = os.environ.get("STONX_CC", "aimd:4")
MIN_RTO = _env_f("STONX_MIN_RTO", 0.2)
FEC_K = int(os.environ.get("STONX_FEC_K", "0"))   # 0 = bez FEC; K = 1 parity na K chunków danych
MAX_RTO = 1.0
SNAP_RX_TTL = 10.0


def _factory():
    kind, _, arg = CC_SPEC.partition(":")
    if kind == "aimd":
        return lambda: AIMD(init=float(arg or 4))
    if kind == "daimd":
        return lambda: DelayAIMD(init=float(arg or 4))
    return lambda: FixedWindow(int(arg or 16))


CC_FACTORY = _factory()
_cc_by_ip = {}
_cc_lock = threading.Lock()


def cc_for(ip):
    with _cc_lock:
        return _cc_by_ip.setdefault(ip, CC_FACTORY())


# --- ślad cwnd (do korelacji z RTT zleceń) ---
TRACE_FIELDS = ["timestamp_wall", "timestamp_mono_ns", "peer", "transfer_id", "cc", "t_ms", "cwnd", "inflight", "srtt_ms", "event"]
_trace_lock = threading.Lock()


def _trace_path():
    return Path(os.environ.get("STONX_RUN_DIR", ".")).resolve() / "cwnd_trace.csv"


def _write_trace(rows):
    if not rows:
        return
    path = _trace_path()
    with _trace_lock:
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            if new:
                w.writerow(TRACE_FIELDS)
            w.writerows(rows)


def _make_socket():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP,
                     getattr(socket, "IP_MTU_DISCOVER", 10),
                     getattr(socket, "IP_PMTUDISC_DO", 2))
    except OSError:
        pass
    return s


def _noop(**_kw):
    pass


def _parity_msgs(tid, parts, k):
    """block_start -> datagram parity; wysyłany po pierwszej transmisji ostatniego chunka bloku."""
    total, last_len = len(parts), len(parts[-1])
    out = {}
    for start in range(0, total, k):
        block = parts[start:start + k]
        out[start + len(block) - 1] = protocol.pack_snap_parity(
            tid, start, len(block), total, last_len, protocol.xor_chunks(block, protocol.SNAP_CHUNK))
    return out


def send_snapshot(ip, port, tid, payload, cc, rto=0.2, max_retries=8, trace=None, on_event=_noop, fec_k=None,
                  auth_key=None, enc=False):
    """on_event(direction, msg_type, size, sequence) - callback do logu zdarzeń serwera."""
    srtt = getattr(cc, "srtt", None)
    rttvar = getattr(cc, "rttvar", None)
    rto = max(getattr(cc, "rto", rto), MIN_RTO)

    # auth_key: nonce (8 B) w każdym chunku zmniejsza dane w datagramie, żeby nie przekroczyć MTU;
    # enc: dodatkowo znacznik AES-GCM (16 B), nonce szyfrowane razem z danymi
    enc = bool(enc and auth_key)
    sec_per_chunk = (protocol.RUDP_NONCE if auth_key else 0) + (protocol.RUDP_TAG if enc else 0)
    chunk = protocol.SNAP_CHUNK - sec_per_chunk
    parts = [payload[i:i + chunk] for i in range(0, len(payload), chunk)] or [b""]
    total = len(parts)
    nonces = [secrets.token_bytes(protocol.RUDP_NONCE) for _ in parts] if auth_key else [b""] * total
    if enc:
        import security
        bodies = [security.rudp_seal(auth_key, tid, i, total, nonces[i] + p) for i, p in enumerate(parts)]
    else:
        bodies = [nonces[i] + p for i, p in enumerate(parts)]
    msgs = [protocol.pack_snap_data(tid, i, total, b) for i, b in enumerate(bodies)]
    fec_k = FEC_K if fec_k is None else fec_k
    if auth_key and not enc:
        fec_k = 0   # chunk odtworzony z XOR nie ma nonce -> odbiorca nie umie go potwierdzić (enc: nonce w szyfrogramie)
    parity = _parity_msgs(tid, bodies, fec_k) if fec_k > 0 and total > 1 else {}

    sock = _make_socket()
    sock.connect((ip, port))

    inflight = {}                           # idx -> [czas_wysłania, retries, późniejsze_ACK, nr_transmisji]
    tx_no = 0
    acked = 0
    next_idx = 0
    last_loss = 0.0
    stats = {"parts": total, "bytes": len(payload), "sent": 0, "retx": 0,
             "timeouts": 0, "fast_retx": 0, "losses": 0,
             "data_bytes": 0, "retx_bytes": 0, "ack_bytes": 0, "acks": 0,
             "parity_sent": 0, "parity_bytes": 0, "fec_acks": 0, "ack_rejected": 0, "ok": False,
             "sec_bytes": 0, "enc": int(enc)}   # sec_bytes: nonce + znacznik GCM we wszystkich wysłanych chunkach
    t0 = time.monotonic()

    def mark(event):
        if trace is not None:
            trace.append((time.time(), time.monotonic_ns(), (time.monotonic() - t0) * 1000, cc.cwnd, len(inflight),
                          "" if srtt is None else srtt * 1000, event))

    def send(idx, retx):
        """Zwraca czas sprzed send(): wywłaszczenie wątku (GIL) po wysłaniu może wtedy tylko
        wydłużyć próbkę RTT. Znacznik po send() dawał próbki krótsze od fizycznego RTT,
        co psuło min_rtt w daimd (okno zostawało na 1)."""
        nonlocal tx_no
        tx_no += 1
        t_sent = time.monotonic()
        sock.send(msgs[idx])
        n = len(msgs[idx])
        stats["sent"] += 1
        stats["sec_bytes"] += sec_per_chunk
        if retx:
            stats["retx"] += 1
            stats["retx_bytes"] += n
        else:
            stats["data_bytes"] += n
        on_event(direction="TX", msg_type="snap_data_retx" if retx else protocol.MSG_SNAP_DATA,
                 size=n, sequence=idx)
        return t_sent

    def retransmit(idx, st, now, reason):
        nonlocal last_loss, rto
        stats["timeouts" if reason == "timeout" else "fast_retx"] += 1
        if st[0] >= last_loss:              # jedno zdarzenie straty na okno
            cc.on_loss(reason)
            last_loss = now
            stats["losses"] += 1
            if reason == "timeout":
                rto = min(rto * 2, MAX_RTO)
            mark(reason)
        t_sent = send(idx, True)
        st[0], st[1], st[2], st[3] = t_sent, st[1] + 1, 0, tx_no

    try:
        while acked < total:
            now = time.monotonic()

            # 1. timeouty
            for idx, st in list(inflight.items()):
                if now - st[0] >= rto:
                    if st[1] >= max_retries:
                        return stats
                    retransmit(idx, st, now, "timeout")

            # 2. nowe części w granicach okna
            while next_idx < total and len(inflight) < cc.window():
                t_sent = send(next_idx, False)
                inflight[next_idx] = [t_sent, 0, 0, tx_no]
                pmsg = parity.get(next_idx)
                if pmsg is not None:        # parity poza oknem, bez potwierdzeń i retransmisji
                    sock.send(pmsg)
                    stats["parity_sent"] += 1
                    stats["parity_bytes"] += len(pmsg)
                    on_event(direction="TX", msg_type=protocol.MSG_SNAP_PARITY, size=len(pmsg),
                             sequence=next_idx)
                next_idx += 1

            # 3. ACK
            deadline = min(st[0] for st in inflight.values()) + rto
            sock.settimeout(max(0.001, deadline - time.monotonic()))
            try:
                data = sock.recv(64)
            except socket.timeout:
                continue
            except ConnectionRefusedError:
                return stats

            if len(data) < 11:
                continue
            m_type, _ = protocol.unpack_header(data[:5])
            if m_type != protocol.MSG_SNAP_ACK:
                continue
            a_tid, idx, flags = protocol.unpack_snap_ack(data[5:])
            if auth_key:
                mac = data[12:12 + protocol.RUDP_MAC]
                if (a_tid != tid or idx >= total
                        or not _hmac.compare_digest(mac, security_mac(auth_key, tid, idx, nonces[idx]))):
                    stats["ack_rejected"] += 1      # sfałszowane / przedwczesne ACK - nie zmienia okna ani stanu
                    on_event(direction="RX", msg_type="snap_ack_rejected", size=len(data), sequence=idx)
                    continue
            stats["acks"] += 1
            stats["ack_bytes"] += len(data)
            on_event(direction="RX", msg_type=protocol.MSG_SNAP_ACK, size=len(data), sequence=idx)
            st = inflight.pop(idx, None) if a_tid == tid else None
            if st is None:
                continue

            acked += 1
            rtt = None
            if flags & protocol.ACK_FEC_RECOVERED:
                stats["fec_acks"] += 1
            elif st[1] == 0:                # Karn: RTT tylko z nieretransmitowanych (i nie z FEC)
                rtt = time.monotonic() - st[0]
                if srtt is None:
                    srtt, rttvar = rtt, rtt / 2
                else:
                    rttvar = 0.75 * rttvar + 0.25 * abs(srtt - rtt)
                    srtt = 0.875 * srtt + 0.125 * rtt
                rto = min(MAX_RTO, max(MIN_RTO, srtt + 4 * rttvar))
            cc.on_ack(rtt)
            mark("ack")

            # fast retransmit: 3 ACK-i dla części wysłanych PÓŹNIEJ niż ostatnia transmisja
            # starszej = starsza zginęła (bez warunku czasu retx byłby powtarzany fałszywie)
            now = time.monotonic()
            for j, sj in list(inflight.items()):
                # z FEC liczymy tylko ACK-i spoza bloku j (parity bloku idzie zaraz po jego końcu),
                # inaczej fast retx wyprzedza odtworzenie z XOR i FEC jest tylko narzutem
                if j < idx and st[3] > sj[3] and (not parity or idx >= (j // fec_k + 1) * fec_k):
                    sj[2] += 1
                    if sj[2] == 3:
                        retransmit(j, sj, now, "fast_retx")

        stats["ok"] = True
        return stats
    finally:
        cc.srtt, cc.rttvar, cc.rto = srtt, rttvar, rto
        stats["ms"] = (time.monotonic() - t0) * 1000
        stats["cwnd"] = cc.cwnd
        sock.close()


def security_mac(key, tid, idx, nonce):
    import security   # leniwy import: snapshot_udp działa też bez części bezpieczeństwa
    return security.rudp_mac(key, tid, idx, nonce)


def run(ip, port, tid, payload, cc, on_event=_noop, auth_key=None, enc=False):
    """Jeden transfer na klienta naraz (wspólny stan CC), kolejne czekają na lock."""
    trace = []
    with cc.lock:
        stats = send_snapshot(ip, port, tid, payload, cc, trace=trace, on_event=on_event, auth_key=auth_key,
                              enc=enc)
    _write_trace([(f"{wall:.6f}", ns, ip, tid, CC_SPEC, f"{t:.3f}", f"{w:.3f}", infl,
                   srtt if srtt == "" else f"{srtt:.3f}", ev)
                  for wall, ns, t, w, infl, srtt, ev in trace])
    return stats
