"""S4 - ataki na dostępność z prawdziwego konta (albo bez, dla brute force).

  --mode orders      --conns N --rate R: N połączeń, każde R zleceń/s (0 = ile się da). Np. 4 x 0 = zalew,
                     100 x 40 = zalew rozłożony na połączenia, każde POD limitem token bucket (50/s).
  --mode bruteforce  --conns N: zgadywanie hasła z listy (prawdziwe na pozycji --crack-at), synchronicznie;
                     każda próba kosztuje serwer scrypt (STONX_PW_HASH) -> brute force jest też atakiem na CPU.
Po zerwaniu połączenia (ban) napastnik próbuje połączyć się ponownie co 0,5 s.
"""
import argparse
import itertools
import socket
import threading
import time

from common import Attack, protocol, read_messages, tcp_login


class Flooder(Attack):
    def __init__(self, a):
        super().__init__(f"flood_{a.mode}")
        self.a = a
        self.stats.update(mode=a.mode, conns=a.conns, rate=a.rate, orders_sent=0, order_resps=0,
                          orders_rate_limited=0, login_attempts=0, login_ok=0, connects=0, connect_fail=0,
                          disconnects=0, cracked=0, cracked_after_s="")
        self.guess = itertools.count()
        self.guess_lock = threading.Lock()

    # ---- zlecenia ----
    def drain(self, sock):
        buf = bytearray()
        try:
            while self.running:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                off = 0
                while len(buf) - off >= 5:
                    m_type, m_len = protocol.unpack_header(buf[off:off + 5])
                    if len(buf) - off < 5 + m_len:
                        break
                    if m_type == protocol.MSG_ORDER_RESP:
                        self.inc("order_resps")
                        if buf[off + 5] == 9:      # ORDER_STATUS_RATE_LIMITED po stronie serwera
                            self.inc("orders_rate_limited")
                    off += 5 + m_len
                del buf[:off]
        except OSError:
            pass

    def orders_conn(self):
        msg = protocol.pack_order_req(0, "StonX", 1)
        burst = msg * 50
        while self.running:
            try:
                sock = tcp_login(self.a.login, self.a.password)
                self.inc("connects")
            except OSError:
                self.inc("connect_fail")
                time.sleep(0.5)
                continue
            reader = threading.Thread(target=self.drain, args=(sock,), daemon=True)
            reader.start()
            try:
                interval = 1.0 / self.a.rate if self.a.rate else 0
                nxt = time.monotonic()
                while self.running and reader.is_alive():
                    if interval:
                        sock.sendall(msg)
                        self.inc("orders_sent")
                        nxt += interval
                        time.sleep(max(0.0, nxt - time.monotonic()))
                    else:
                        sock.sendall(burst)
                        self.inc("orders_sent", 50)
            except OSError:
                pass
            self.inc("disconnects")
            try:
                sock.close()
            except OSError:
                pass
            time.sleep(0.5)

    # ---- brute force ----
    def brute_conn(self):
        while self.running:
            try:
                sock = tcp_login(self.a.login, "x")   # pierwsza próba z otwarciem połączenia
                self.inc("connects")
                self.inc("login_attempts")
                read_messages(sock, until_type=protocol.MSG_RESPONSE)
            except OSError:
                self.inc("connect_fail")
                time.sleep(0.5)
                continue
            try:
                while self.running:
                    with self.guess_lock:
                        n = next(self.guess)
                    pw = self.a.password if n == self.a.crack_at else f"pw{n:06d}"
                    sock.sendall(protocol.pack_login_req(self.a.login, pw))
                    self.inc("login_attempts")
                    msgs = read_messages(sock, until_type=protocol.MSG_RESPONSE, timeout=5.0)
                    if not msgs:
                        break
                    resp = [p for t, p in msgs if t == protocol.MSG_RESPONSE]
                    if resp and resp[-1][0] == 0:
                        self.inc("login_ok")
                        if not self.stats["cracked"]:
                            self.stats["cracked"] = 1
                            self.stats["cracked_after_s"] = round((time.monotonic_ns() - self.t0) / 1e9, 2)
                            self.event("cracked", pw)
            except (OSError, ValueError):
                pass
            self.inc("disconnects")
            time.sleep(0.5)

    def run(self):
        target = self.orders_conn if self.a.mode == "orders" else self.brute_conn
        threads = [threading.Thread(target=target, daemon=True) for _ in range(self.a.conns)]
        for t in threads:
            t.start()
            time.sleep(0.005)
        while self.running:
            time.sleep(0.2)
        time.sleep(0.3)
        self.save()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["orders", "bruteforce"], default="orders")
    ap.add_argument("--conns", type=int, default=4)
    ap.add_argument("--rate", type=float, default=0, help="zleceń/s na połączenie (0 = bez limitu)")
    ap.add_argument("--login", default="kacper")
    ap.add_argument("--password", default="kacper")
    ap.add_argument("--crack-at", type=int, default=2000, help="pozycja prawdziwego hasła na liście")
    Flooder(ap.parse_args()).run()
