import os
import socket
import time

import protocol


class FixedWindow:
    def __init__(self, size=16):
        self.size = size
        self.cwnd = float(size)

    def window(self):
        return self.size

    def on_ack(self):
        pass

    def on_loss(self):
        pass


class AIMD:
    def __init__(self, init=4.0, min_w=1.0, max_w=64.0, beta=0.5):
        self.cwnd, self.min_w, self.max_w, self.beta = init, min_w, max_w, beta

    def window(self):
        return max(1, int(self.cwnd))

    def on_ack(self):                       # +1 część na RTT
        self.cwnd = min(self.max_w, self.cwnd + 1.0 / self.cwnd)

    def on_loss(self):                      # x0.5
        self.cwnd = max(self.min_w, self.cwnd * self.beta)


CC_SPEC = os.environ.get("STONX_CC", "aimd:4")
MIN_RTO = float(os.environ.get("STONX_MIN_RTO", "0.2"))
MAX_RTO = 1.0


def _factory():
    kind, _, arg = CC_SPEC.partition(":")
    if kind == "aimd":
        return lambda: AIMD(init=float(arg or 4))
    return lambda: FixedWindow(int(arg or 16))


CC_FACTORY = _factory()
_cc_by_ip = {}


def cc_for(ip):
    return _cc_by_ip.setdefault(ip, CC_FACTORY())


def _make_socket():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP,
                     getattr(socket, "IP_MTU_DISCOVER", 10),
                     getattr(socket, "IP_PMTUDISC_DO", 2))
    except OSError:
        pass
    return s


def send_snapshot(ip, port, tid, payload, cc, rto=0.2, max_retries=8, trace=None):
    srtt = getattr(cc, "srtt", None)
    rttvar = getattr(cc, "rttvar", None)
    rto = max(getattr(cc, "rto", rto), MIN_RTO)

    chunk = protocol.SNAP_CHUNK
    parts = [payload[i:i + chunk] for i in range(0, len(payload), chunk)] or [b""]
    total = len(parts)
    msgs = [protocol.pack_snap_data(tid, i, total, p) for i, p in enumerate(parts)]

    sock = _make_socket()
    sock.connect((ip, port))

    inflight = {}                           # idx -> [czas_wysłania, retries, późniejsze_ACK]
    acked = 0
    next_idx = 0
    srtt = rttvar = None
    last_loss = 0.0
    stats = {"parts": total, "bytes": len(payload), "sent": 0, "retx": 0,
             "losses": 0, "ok": False}
    t0 = time.monotonic()

    def mark(event):
        if trace is not None:
            trace.append(((time.monotonic() - t0) * 1000, cc.cwnd, len(inflight), event))

    def retransmit(idx, st, now, reason):
        nonlocal last_loss, rto
        if st[0] >= last_loss:              # jedno zdarzenie straty na okno
            cc.on_loss()
            last_loss = now
            stats["losses"] += 1
            if reason == "timeout":
                rto = min(rto * 2, MAX_RTO)
            mark(reason)
        sock.send(msgs[idx])
        st[0], st[1], st[2] = now, st[1] + 1, 0
        stats["sent"] += 1
        stats["retx"] += 1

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
                sock.send(msgs[next_idx])
                inflight[next_idx] = [time.monotonic(), 0, 0]
                next_idx += 1
                stats["sent"] += 1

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
            a_tid, idx = protocol.unpack_snap_ack(data[5:])
            st = inflight.pop(idx, None) if a_tid == tid else None
            if st is None:
                continue

            acked += 1
            cc.on_ack()
            mark("ack")

            if st[1] == 0:                  # Karn
                rtt = time.monotonic() - st[0]
                if srtt is None:
                    srtt, rttvar = rtt, rtt / 2
                else:
                    rttvar = 0.75 * rttvar + 0.25 * abs(srtt - rtt)
                    srtt = 0.875 * srtt + 0.125 * rtt
                rto = min(MAX_RTO, max(MIN_RTO, srtt + 4 * rttvar))

            # fast retransmit: 3 ACK-i dla późniejszych części = starsza zginęła
            now = time.monotonic()
            for j, sj in list(inflight.items()):
                if j < idx:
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


def run(ip, port, tid, payload, cc):
    trace = []
    stats = send_snapshot(ip, port, tid, payload, cc, trace=trace)
    ms = stats.get("ms", 0) or 1

    if stats["parts"] > 1:
        label = CC_SPEC.replace(":", "")
        with open(f"cwnd_{label}.csv", "a") as f:
            for t, cwnd, infl, ev in trace:
                f.write(f"{ip};{tid};{t:.2f};{cwnd:.2f};{infl};{ev}\n")
        print(f"[{CC_SPEC}] {ip} tid={tid} {stats} goodput={stats['bytes'] / ms:.0f} KB/s")
    return stats