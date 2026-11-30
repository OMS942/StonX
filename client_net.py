import os
import secrets
import socket
import threading
import time
import protocol
import security
import struct
import logging
import csv
import sys

from pathlib import Path
from collections import deque

from signals import ClientSignals

MCAST_GRP = "239.255.0.1"
PORT = 5000


def create_logger(name):
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        logger.addHandler(handler)
    return logger


class StonXClient:
    SNAP_TRANSPORTS = ("tcp", "tcp_sep", "rudp")

    def __init__(self, client_id="unknown", metrics_file=None, request_timeout=5.0, snap_transport="rudp"):
        # tcp     - snapshot na tym samym połączeniu TCP co zlecenia (wariant A)
        # tcp_sep - snapshot na osobnym połączeniu TCP (wariant A', bez head-of-line blocking)
        # rudp    - snapshot przez UDP (snapshot_udp.py, warianty B/C/C'/D)
        assert snap_transport in self.SNAP_TRANSPORTS, snap_transport
        self.snap_transport = snap_transport
        self.client_id = client_id
        self.request_timeout = request_timeout
        self.log = create_logger(f"StonXClient.{client_id}")

        self.signals = ClientSignals()
        self.is_connected = False
        self.is_logged_in = False
        self.server_found = False
        self.running = True
        self.tcp_port = None
        self.tcp_ip = None

        # 1. Gniazdo wysyłające DISCOVERY (Port losowy)
        # Nie bindujemy go do PORT (5000)! System sam przypisze wolny port ephemeral (np. 43123).
        self.sock_UDP_disc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_UDP_disc.settimeout(0.5)

        # 2. Gniazdo odbierające PRICE_UPDATE oraz DISCOVERY_RESP (Port 5000)
        self.sock_UDP_feed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_UDP_feed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock_UDP_feed.bind(("", PORT))  # Tutaj bindowanie do 5000 jest potrzebne dla Feedu!
        self.sock_UDP_feed.settimeout(0.1)

        self.sock_UDP_snap = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_UDP_snap.bind(("", 0))
        self.sock_UDP_snap.settimeout(0.1)
        self.snap_port = self.sock_UDP_snap.getsockname()[1]
        self.snap_rx = {}  # tid -> {"total", "parts", "bytes"}
        self.snap_done = deque(maxlen=256)  # żeby spóźnione duplikaty nie tworzyły nowego transferu

        group = socket.inet_aton(MCAST_GRP)
        mreq = struct.pack("4sL", group, socket.INADDR_ANY)
        self.sock_UDP_feed.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

        self.sock_TCP = None
        self.sock_TCP_snap = None
        self.tls_ctx = security.client_context() if security.TLS else None
        self.feed_verifier = None   # ustawiany po MSG_FEED_KEY (STONX_FEED_AUTH != none)
        self.snap_keys = {}         # request_id -> klucz transferu RUDP (STONX_RUDP_AUTH)
        # S3, złośliwy klient: po każdym chunku potwierdza N kolejnych, jeszcze nieodebranych (optimistic ACK)
        self.optack = int(os.environ.get("STONX_CLIENT_OPTACK", "0"))
        self.optack_sent = 0
        # FEC feedu (STONX_FEED_FEC, to samo env co serwer): rep:R albo xor:K
        fec_mode, _, fec_n = os.environ.get("STONX_FEED_FEC", "none").partition(":")
        self.feed_xor_k = int(fec_n) if fec_mode == "xor" and fec_n.isdigit() else 0
        self.feed_last = None       # ostatni seq przekazany aplikacji (rep/xor)
        self.xor_pending = {}       # seq -> (ticker, price, ts), czeka na wydanie w kolejności
        self.xor_blocks = {}        # początek bloku -> {seq: ładunek ST_PRICE_UPDATE}
        self.xor_parity = {}        # początek bloku -> XOR ładunków
        self.tcp_snap_send_lock = threading.Lock()
        self.tcp_send_lock = threading.Lock()

        self.next_order_id = 1
        self.next_snapshot_id = 1
        self.pending_orders = deque()
        self.pending_snapshots = deque()
        self.pending_login = None
        self.last_discovery_send_ns = None
        self.pending_lock = threading.Lock()

        self.metrics_file = None
        self.metrics_writer = None
        self.metrics_lock = threading.Lock()

        self.metrics_data = []

        if metrics_file:
            metrics_path = Path(metrics_file)
            metrics_path.parent.mkdir(parents=True, exist_ok=True)
            self.metrics_file = open(
                metrics_path, "w", newline="", encoding="utf-8"
            )
            self.metrics_writer = csv.writer(self.metrics_file, delimiter=";")
            self.metrics_writer.writerow([
                "timestamp_wall",
                "timestamp_mono_ns",
                "client_id",
                "event",
                "message_type",
                "request_id",
                "sequence",
                "bytes",
                "rtt_ms",
                "lost_packets",
                "detail",
            ])
            self.metrics_file.flush()

        self.timeout_thread = threading.Thread(
            target=self.timeout_loop, daemon=True
        )
        self.timeout_thread.start()

    # --- FEC XOR feedu: ticki wydawane aplikacji w kolejności; luka czeka na parzystość bloku ---

    def _xor_add(self, seq, ticker, price, ts, payload):
        if self.feed_last is None:
            self.feed_last = seq - 1
        if seq <= self.feed_last:
            return
        k = self.feed_xor_k
        self.xor_blocks.setdefault(seq - seq % k, {})[seq] = payload
        self.xor_pending[seq] = (ticker, price, ts)
        self._xor_flush()

    def _xor_recover(self, nxt):
        k = self.feed_xor_k
        start = nxt - nxt % k
        par = self.xor_parity.get(start)
        have = self.xor_blocks.get(start, {})
        if par is None or len(have) != k - 1 or nxt in have:
            return False
        acc = bytearray(par)
        for p in have.values():
            acc = bytearray(a ^ b for a, b in zip(acc, p))
        seq, ticker, price, ts = protocol.unpack_price_update(bytes(acc))
        if seq != nxt:
            return False
        have[seq] = bytes(acc)
        self.xor_pending[seq] = (ticker.decode("ascii"), price, ts)
        self.record_metric("fec_recovered", "price_update", sequence=seq, detail="xor")
        return True

    def _xor_flush(self):
        k = self.feed_xor_k
        while self.xor_pending:
            nxt = self.feed_last + 1
            if nxt in self.xor_pending or self._xor_recover(nxt):
                ticker, price, ts = self.xor_pending.pop(nxt)
                self.feed_last = nxt
                self.signals.price_update.emit(nxt, ticker, price, ts)
                continue
            if max(self.xor_pending) // k > nxt // k:
                # przyszedł tick z kolejnego bloku, a parzystość nie wystarczyła (>1 strata albo zgubiona
                # parzystość): wydajemy dalej z luką, aplikacja wykryje ją i wyśle NACK
                self.record_metric("fec_unrecoverable", "price_update", sequence=nxt, detail="xor")
                self.feed_last = min(self.xor_pending) - 1
                continue
            break   # czekamy na parzystość albo kolejne ticki bloku
        old = self.feed_last - 2 * k
        for d in (self.xor_blocks, self.xor_parity):
            for s in [s for s in d if s < old]:
                del d[s]

    def record_metric(self, event, message_type="", request_id="", sequence="", bytes_count="", rtt_ms="",
                      lost_packets="", detail=""):
        if not self.metrics_file:
            return
        # Bez blokad i zapisu na dysk w trakcie testu!
        self.metrics_data.append((
            time.time(), time.monotonic_ns(), self.client_id,
            event, message_type, request_id, sequence, bytes_count, rtt_ms, lost_packets, detail
        ))

    def start_discovery_loop(self):
        threading.Thread(
            target=self.discovery_loop, daemon=True
        ).start()

    def discovery_loop(self):
        message = protocol.pack_discovery_req()

        while self.running and not self.server_found:
            try:
                # 1. Wysyłamy prośbę z gniazda disc
                send_time = time.monotonic_ns()
                self.sock_UDP_disc.sendto(message, (MCAST_GRP, PORT))
                self.record_metric("send", "discovery_req", bytes_count=len(message))
                self.log.info("Sending DISCOVERY...")

                # 2. Czekamy na odpowiedź bezpośrednio na tym samym gnieździe!
                data, addr = self.sock_UDP_disc.recvfrom(4096)
                recv_time = time.monotonic_ns()

                if len(data) >= 5:
                    m_type, m_len = protocol.unpack_header(data[:5])
                    payload = data[5:5 + m_len]

                    if m_type == protocol.MSG_DISCOVERY_RESP:
                        rtt_ms = (recv_time - send_time) / 1_000_000
                        m_tcp_port = protocol.unpack_discovery_resp(payload)

                        self.tcp_port = m_tcp_port[0]
                        self.tcp_ip = addr[0]
                        self.server_found = True

                        self.record_metric(
                            "receive", "discovery_resp",
                            bytes_count=len(data), rtt_ms=rtt_ms,
                            detail=f"{addr[0]}:{self.tcp_port}"
                        )
                        self.log.info(f"Found StonX server at: {addr} (RTT: {rtt_ms:.2f} ms)")
                        break

            except socket.timeout:
                # Brak odpowiedzi w ciągu 0.5s - próba w następnym obiegu pętli
                pass
            except Exception:
                if self.running:
                    self.log.exception("Discovery error")

            time.sleep(1)

    def start_listen_udp(self):
        threading.Thread(
            target=self.udp_loop, daemon=True
        ).start()

        threading.Thread(
            target=self.snap_loop, daemon=True
        ).start()

    def udp_loop(self):
        while self.running:
            try:
                data, addr = self.sock_UDP_feed.recvfrom(65535)
                if len(data) < 5:
                    self.record_metric(
                        "invalid_packet", "udp",
                        bytes_count=len(data), detail="packet_too_short"
                    )
                    continue

                m_type, m_len = protocol.unpack_header(data[:5])
                payload = data[5:5 + m_len]

                if m_type in (protocol.MSG_PRICE_UPDATE, protocol.MSG_PRICE_AUTH):
                    if security.FEED_AUTH != "none":
                        if m_type != protocol.MSG_PRICE_AUTH or self.feed_verifier is None:
                            self.record_metric("feed_rejected", "price_update", bytes_count=len(data),
                                               detail=f"unauthenticated;src={addr[0]}")
                            continue
                        parsed = self.feed_verifier.verify(payload)
                        if parsed is None:
                            self.record_metric("feed_rejected", "price_update", bytes_count=len(data),
                                               detail=f"bad_tag;src={addr[0]}")
                            continue
                        seq, ticker, price, ts = parsed
                    elif m_type == protocol.MSG_PRICE_UPDATE:
                        seq, ticker, price, ts = protocol.unpack_price_update(payload)
                    else:
                        continue

                    # cena w detail -> security_metrics porównuje z logiem napastnika (sfałszowane ticki)
                    self.record_metric(
                        "receive", "price_update",
                        sequence=seq,
                        bytes_count=len(data),
                        detail=f"p={price:.6f}",
                    )
                    if self.feed_xor_k and m_type == protocol.MSG_PRICE_UPDATE:
                        self._xor_add(seq, ticker.decode("ascii"), price, ts, payload)
                    else:
                        self.signals.price_update.emit(
                            seq, ticker.decode("ascii"), price, ts
                        )

                elif m_type == protocol.MSG_PRICE_UPDATE_FEC and security.FEED_AUTH == "none":
                    ticks = protocol.unpack_price_update_fec(payload)
                    newest = ticks[-1][0]
                    self.record_metric("receive", "price_update_fec", sequence=newest, bytes_count=len(data),
                                       detail=f"p={ticks[-1][2]:.6f}")
                    if self.feed_last is None:
                        ticks = ticks[-1:]
                    for seq, ticker, price, ts in ticks:
                        if self.feed_last is not None and seq <= self.feed_last:
                            continue
                        if seq != newest:   # tick zgubiony wcześniej, odzyskany z powtórzenia
                            self.record_metric("fec_recovered", "price_update", sequence=seq, detail="rep")
                        self.feed_last = seq
                        self.signals.price_update.emit(seq, ticker.decode("ascii"), price, ts)

                elif m_type == protocol.MSG_FEED_PARITY and self.feed_xor_k:
                    start, xor = protocol.unpack_feed_parity(payload)
                    self.record_metric("receive", "feed_parity", sequence=start, bytes_count=len(data))
                    self.xor_parity[start] = xor
                    self._xor_flush()

            except socket.timeout:
                continue
            except Exception:
                if self.running:
                    self.log.exception("UDP error")

    def connect_and_login(self, ip, port, login, password):
        try:
            connect_start = time.monotonic_ns()
            self.sock_TCP = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock_TCP.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock_TCP.connect((ip, port))
            self.sock_TCP = self._wrap_tls(self.sock_TCP, connect_start)
            connect_ms = (
                time.monotonic_ns() - connect_start
            ) / 1_000_000

            self.is_connected = True
            self.record_metric(
                "connect", "tcp", rtt_ms=connect_ms,
                detail=f"{ip}:{port}"
            )

            message = protocol.pack_login_req(login, password)
            send_time = time.monotonic_ns()

            with self.pending_lock:
                self.pending_login = send_time
            with self.tcp_send_lock:
                self.sock_TCP.sendall(message)

            self.record_metric(
                "send", "login_req", bytes_count=len(message)
            )
            self.log.info("TCP connected, login request sent")

            threading.Thread(
                target=self.tcp_loop, daemon=True
            ).start()

            if self.snap_transport == "tcp_sep":
                self._connect_snapshot_channel(ip, port, login, password)

        except Exception:
            self.is_connected = False
            self.log.exception("Connection error")
            self.record_metric("connection_error", "tcp")

    def _wrap_tls(self, sock, connect_start, channel="main"):
        if self.tls_ctx is None:
            return sock
        tls_start = time.monotonic_ns()
        sock = self.tls_ctx.wrap_socket(sock, server_hostname=security.SERVER_NAME)
        now = time.monotonic_ns()
        # handshake TLS 1.3 = 1 RTT ponad połączenie TCP
        self.record_metric("tls_handshake", "tcp", rtt_ms=(now - tls_start) / 1e6,
                           detail=f"channel={channel};{sock.version()};{sock.cipher()[0]};"
                                  f"total_ms={(now - connect_start) / 1e6:.3f}")
        return sock

    def _connect_snapshot_channel(self, ip, port, login, password):
        """Drugie połączenie TCP tylko dla snapshotów (wariant A')."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.connect((ip, port))
        sock = self._wrap_tls(sock, time.monotonic_ns(), channel="snap")
        message = protocol.pack_login_req(login, password)
        sock.sendall(message)
        self.sock_TCP_snap = sock
        self.record_metric("send", "login_req_snap_channel", bytes_count=len(message))
        threading.Thread(target=self.tcp_loop, args=(sock, True), daemon=True).start()

    def place_order(self, order_type, ticker, amount):
        try:
            message = protocol.pack_order_req(order_type, ticker, amount)
            request_id = self.next_order_id
            self.next_order_id += 1
            send_time = time.monotonic_ns()

            with self.pending_lock:
                self.pending_orders.append({
                    "id": request_id,
                    "ts_ns": send_time,
                    "timed_out": False,
                })

            with self.tcp_send_lock:
                self.sock_TCP.sendall(message)

            self.record_metric(
                "send", "order_req", request_id=request_id,
                bytes_count=len(message),
                detail=f"side={order_type};ticker={ticker};amount={amount}"
            )

        except Exception:
            self.log.exception("Failed to place order")
            self.record_metric("send_error", "order_req")

    def get_snapshot(self, seq_list):
        try:
            request_id = self.next_snapshot_id
            self.next_snapshot_id += 1
            udp_port = self.snap_port if self.snap_transport == "rudp" else 0   # 0 = odpowiedź po TCP
            key = b""
            if udp_port and security.RUDP_AUTH:   # klucz transferu idzie w żądaniu po TCP(+TLS)
                key = secrets.token_bytes(16)
                self.snap_keys[request_id] = key
                self.snap_keys.pop(request_id - 256, None)
            message = protocol.pack_snapshot_req(request_id, udp_port, seq_list, key)
            send_time = time.monotonic_ns()

            kind = "nack" if seq_list else "full"   # nack = uzupełnienie luk, full = okresowy snapshot
            with self.pending_lock:
                self.pending_snapshots.append({
                    "id": request_id,
                    "ts_ns": send_time,
                    "timed_out": False,
                    "kind": kind,
                })

            if self.snap_transport == "tcp_sep":
                with self.tcp_snap_send_lock:
                    self.sock_TCP_snap.sendall(message)
            else:
                with self.tcp_send_lock:
                    self.sock_TCP.sendall(message)

            self.record_metric(
                "send", "snapshot_req", request_id=request_id,
                bytes_count=len(message), detail=f"kind={kind};transport={self.snap_transport}"
            )
            self.log.info(
                f"Snapshot request sent (request_id={request_id}, transport={self.snap_transport})"
            )
        except Exception:
            self.log.exception("Failed to get snapshot")
            self.record_metric("send_error", "snapshot_req")

    SNAP_RX_TTL_S = 10.0   # niedokończony transfer bez nowych chunków -> porzucony

    def _purge_snap_rx(self):
        now = time.monotonic_ns()
        for tid in [t for t, rx in self.snap_rx.items()
                    if now - rx["last_ns"] > self.SNAP_RX_TTL_S * 1e9]:
            rx = self.snap_rx.pop(tid)
            self.snap_done.append(tid)
            self.record_metric("snap_abandoned", "snapshot_resp", request_id=tid,
                               bytes_count=rx["bytes"],
                               detail=f"chunks={len(rx['parts'])}/{rx['total']}")

    def _snap_rx_get(self, tid, total):
        now = time.monotonic_ns()
        rx = self.snap_rx.get(tid)
        if rx is None:
            rx = self.snap_rx[tid] = {
                "total": total, "parts": {}, "bytes": 0, "first_ns": now, "last_ns": now,
                "dups": 0, "dup_bytes": 0, "acks": 0, "ack_bytes": 0,
                "parity": {}, "parity_rx": 0, "parity_bytes": 0, "fec_recovered": 0, "fec_multi_loss": 0,
            }
        rx["last_ns"] = now
        return rx

    def _ack_mac(self, tid, idx, nonce):
        key = self.snap_keys.get(tid)
        return security.rudp_mac(key, tid, idx, nonce) if key and nonce else b""

    def _send_snap_ack(self, rx, tid, idx, addr, flags=0, nonce=b""):
        ack = protocol.pack_snap_ack(tid, idx, flags, self._ack_mac(tid, idx, nonce))
        self.sock_UDP_snap.sendto(ack, addr)
        rx["acks"] += 1
        rx["ack_bytes"] += len(ack)

    def _try_fec(self, rx, tid, start, addr):
        """XOR: odtwarza chunk, gdy w bloku brakuje dokładnie jednego."""
        k, last_len, par = rx["parity"][start]
        missing = [i for i in range(start, start + k) if i not in rx["parts"]]
        if len(missing) == 1:
            idx = missing[0]
            data = protocol.xor_chunks([par] + [rx["parts"][i] for i in range(start, start + k) if i != idx],
                                       protocol.SNAP_CHUNK)
            rx["parts"][idx] = data[:last_len] if idx == rx["total"] - 1 else data
            rx["fec_recovered"] += 1
            self._send_snap_ack(rx, tid, idx, addr, protocol.ACK_FEC_RECOVERED)
            self.record_metric("fec_recovered", "snap_data", request_id=tid, sequence=idx)
        if len(missing) <= 1:
            del rx["parity"][start]
        return len(missing)

    def _snap_complete(self, tid, rx):
        if len(rx["parts"]) == rx["total"]:
            del self.snap_rx[tid]
            self.snap_done.append(tid)
            full = b"".join(rx["parts"][i] for i in range(rx["total"]))
            self._on_snapshot(tid, full, rx)

    def snap_loop(self):
        last_purge = time.monotonic()
        while self.running:
            if time.monotonic() - last_purge > 1.0:
                self._purge_snap_rx()
                last_purge = time.monotonic()
            try:
                data, addr = self.sock_UDP_snap.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) < 5:
                continue
            m_type, m_len = protocol.unpack_header(data[:5])

            if m_type == protocol.MSG_SNAP_PARITY:
                tid, start, k, total, last_len, par = protocol.unpack_snap_parity(data[5:5 + m_len])
                if tid in self.snap_done:
                    continue
                rx = self._snap_rx_get(tid, total)
                rx["parity_rx"] += 1
                rx["parity_bytes"] += len(data)
                rx["parity"][start] = (k, last_len, par)
                if self._try_fec(rx, tid, start, addr) > 1:
                    rx["fec_multi_loss"] += 1      # >1 strata w bloku - XOR nie wystarczy, czekamy na retx
                self._snap_complete(tid, rx)
                continue

            if m_type != protocol.MSG_SNAP_DATA:
                continue
            tid, idx, total, chunk = protocol.unpack_snap_data(data[5:5 + m_len])
            nonce = b""
            if security.RUDP_AUTH:
                nonce, chunk = chunk[:protocol.RUDP_NONCE], chunk[protocol.RUDP_NONCE:]

            if tid in self.snap_done:   # spóźniony duplikat (ACK zgubiony / retx po komplecie)
                self.sock_UDP_snap.sendto(protocol.pack_snap_ack(tid, idx, 0, self._ack_mac(tid, idx, nonce)), addr)
                self.record_metric("snap_dup_late", "snap_data", request_id=tid, sequence=idx,
                                   bytes_count=len(data))
                continue
            rx = self._snap_rx_get(tid, total)
            self._send_snap_ack(rx, tid, idx, addr, nonce=nonce)
            if self.optack:
                # nonce przyszłych chunków nie znamy -> z STONX_RUDP_AUTH serwer odrzuci te ACK
                fake = b"\0" * protocol.RUDP_NONCE if security.RUDP_AUTH else b""
                for j in range(idx + 1, min(total, idx + 1 + self.optack)):
                    if j not in rx["parts"]:
                        self.sock_UDP_snap.sendto(protocol.pack_snap_ack(tid, j, 0, self._ack_mac(tid, j, fake)), addr)
                        self.optack_sent += 1
            if idx in rx["parts"]:
                rx["dups"] += 1
                rx["dup_bytes"] += len(data)
                continue
            rx["parts"][idx] = chunk
            rx["bytes"] += len(data)
            for start in [st for st, (k, _, _) in rx["parity"].items() if st <= idx < st + k]:
                self._try_fec(rx, tid, start, addr)
            self._snap_complete(tid, rx)

    def _on_snapshot(self, tid, payload, rx):
        history, balance, stocks = protocol.unpack_snapshot(payload)

        snapshot_rtt = ""
        late = False
        kind = ""
        with self.pending_lock:
            for req in self.pending_snapshots:
                if req["id"] == tid:
                    self.pending_snapshots.remove(req)
                    late = req["timed_out"]
                    kind = req["kind"]
                    snapshot_rtt = (time.monotonic_ns() - req["ts_ns"]) / 1_000_000
                    break

        transfer_ms = (rx["last_ns"] - rx["first_ns"]) / 1_000_000
        detail = (f"history_items={len(history)};kind={kind};transport=rudp;chunks={rx['total']};dups={rx['dups']};"
                  f"dup_bytes={rx['dup_bytes']};acks={rx['acks']};ack_bytes={rx['ack_bytes']};"
                  f"transfer_ms={transfer_ms:.3f};parity_rx={rx['parity_rx']};parity_bytes={rx['parity_bytes']};"
                  f"fec_recovered={rx['fec_recovered']};fec_multi_loss={rx['fec_multi_loss']}")
        if late:
            detail += ";late_after_timeout=true"
        last_seq = max((item[2] for item in history), default="")
        self.record_metric("receive", "snapshot_resp", request_id=tid, sequence=last_seq,
                           bytes_count=rx["bytes"], rtt_ms=snapshot_rtt, detail=detail)
        self.signals.snapshot.emit(history, balance, stocks)

    def tcp_loop(self, sock=None, aux=False):
        # aux=True: kanał snapshotów (tcp_sep) - pomijamy odpowiedź logowania i snapshot wysyłany po loginie
        sock = sock or self.sock_TCP
        skip_login_snapshot = aux
        buffer = bytearray()
        try:
            while self.running:
                chunk = sock.recv(65536)  # Pobieramy paczkę z sieci
                if not chunk:
                    break
                buffer.extend(chunk)

                offset = 0
                buf_len = len(buffer)

                # Parsujemy pakiety wskazując palcem (offset), zamiast ucinać tablicę
                while buf_len - offset >= 5:
                    m_type, m_len = protocol.unpack_header(buffer[offset:offset + 5])
                    total_len = 5 + m_len

                    if buf_len - offset < total_len:
                        break  # Czekamy na resztę ramki w następnym recv()

                    payload = bytes(buffer[offset + 5: offset + total_len])
                    offset += total_len  # Przesuwamy wskaźnik

                    total_bytes = total_len

                    if aux and m_type == protocol.MSG_RESPONSE:
                        self.record_metric("receive", "login_resp_snap_channel", bytes_count=total_bytes)
                        continue
                    if aux and skip_login_snapshot and m_type == protocol.MSG_SNAPSHOT:
                        skip_login_snapshot = False
                        continue

                    if m_type == protocol.MSG_RESPONSE:
                        state, code = protocol.unpack_response(payload)
                        success = state == 0
                        msg_text = protocol.MESSAGES.get(code, "Unknown")

                        login_rtt = ""
                        with self.pending_lock:
                            if self.pending_login is not None:
                                login_rtt = (
                                                    time.monotonic_ns() - self.pending_login
                                            ) / 1_000_000
                                self.pending_login = None

                        self.record_metric(
                            "receive", "login_resp",
                            bytes_count=total_bytes,
                            rtt_ms=login_rtt,
                        )

                        self.is_logged_in = success
                        if not success:
                            try:
                                self.sock_TCP.close()
                            except Exception:
                                pass
                            self.is_connected = False

                        # Wywołuj sygnały GUI tylko jeśli klient ma podłączone GUI
                        if hasattr(self.signals, 'login_result'):
                            self.signals.login_result.emit(success, msg_text)


                    elif m_type == protocol.MSG_SNAPSHOT:
                        history, balance, stocks = protocol.unpack_snapshot(payload)

                        last_seq = max((item[2] for item in history), default=0)

                        snapshot_rtt = ""
                        request_id = ""
                        late = False
                        kind = "login"          # snapshot bez żądania = wysłany po zalogowaniu
                        with self.pending_lock:
                            if self.pending_snapshots:
                                request = self.pending_snapshots.popleft()
                                request_id = request["id"]
                                late = request["timed_out"]
                                kind = request["kind"]
                                snapshot_rtt = (
                                                       time.monotonic_ns() - request["ts_ns"]
                                               ) / 1_000_000

                        detail = f"history_items={len(history)};kind={kind};transport=tcp"
                        if late:
                            detail += ";late_after_timeout=true"

                        self.record_metric(
                            "receive", "snapshot_resp",
                            request_id=request_id,
                            sequence=last_seq,
                            bytes_count=total_bytes,
                            rtt_ms=snapshot_rtt,
                            detail=detail,
                        )
                        if hasattr(self.signals, 'snapshot'):
                            self.signals.snapshot.emit(history, balance, stocks)

                    elif m_type == protocol.MSG_FEED_KEY:
                        mode, epoch, key = protocol.unpack_feed_key(payload)
                        self.feed_verifier = security.FeedVerifier(mode, epoch, key)
                        self.record_metric("receive", "feed_key", bytes_count=total_bytes, detail=mode)

                    elif m_type == protocol.MSG_ORDER_RESP:
                        (
                            status,
                            ticker,
                            stock_amount,
                            avg_price,
                            current_balance,
                        ) = protocol.unpack_order_resp(payload)

                        order_rtt = ""
                        request_id = ""
                        late = False
                        with self.pending_lock:
                            if self.pending_orders:
                                request = self.pending_orders.popleft()
                                request_id = request["id"]
                                late = request["timed_out"]
                                order_rtt = (
                                                    time.monotonic_ns() - request["ts_ns"]
                                            ) / 1_000_000

                        detail = (
                            f"status={status};"
                            f"ticker={ticker.decode('ascii')}"
                        )
                        if late:
                            detail += ";late_after_timeout=true"

                        self.record_metric(
                            "receive", "order_resp",
                            request_id=request_id,
                            bytes_count=total_bytes,
                            rtt_ms=order_rtt,
                            detail=detail,
                        )
                        if hasattr(self.signals, 'order_result'):
                            self.signals.order_result.emit(
                                status,
                                ticker.decode("ascii"),
                                avg_price,
                                stock_amount,
                                current_balance,
                            )

                    else:
                        self.record_metric(
                            "receive", f"unknown_{m_type}",
                            bytes_count=total_bytes,
                        )

                # PRZESUWAMY BUFOR TYLKO RAZ DLA CAŁEJ PACZKI PAKIETÓW!
                if offset > 0:
                    del buffer[:offset]

        except Exception:
            if self.running:
                self.log.exception("TCP Error")
                self.record_metric("tcp_error", "tcp")
        finally:
            if not aux:
                self.is_connected = False

    def timeout_loop(self):
        while self.running:
            now = time.monotonic_ns()
            timeout_ns = int(self.request_timeout * 1_000_000_000)

            with self.pending_lock:
                for request in self.pending_orders:
                    if request["timed_out"]:
                        continue
                    age = now - request["ts_ns"]
                    if age >= timeout_ns:
                        request["timed_out"] = True
                        self.record_metric(
                            "timeout", "order_req",
                            request_id=request["id"],
                            rtt_ms=age / 1_000_000,
                        )

                for request in self.pending_snapshots:
                    if request["timed_out"]:
                        continue
                    age = now - request["ts_ns"]
                    if age >= timeout_ns:
                        request["timed_out"] = True
                        self.record_metric(
                            "timeout", "snapshot_req",
                            request_id=request["id"],
                            rtt_ms=age / 1_000_000,
                        )

            time.sleep(0.25)

    def close(self):
        if not self.running:
            return

        self.running = False
        self.is_connected = False
        self.is_logged_in = False

        for sock in (
            self.sock_UDP_disc,
            self.sock_UDP_feed,
            self.sock_TCP,
            self.sock_TCP_snap,
            self.sock_UDP_snap,
        ):
            if sock is None:
                continue
            try:
                sock.close()
            except Exception:
                pass

        if self.optack:
            self.record_metric("optack_total", "snap_ack", bytes_count=self.optack_sent)
        if self.metrics_writer and self.metrics_data:
            self.metrics_writer.writerows(self.metrics_data)
            self.metrics_file.flush()

        self.log.info("Client stopped")