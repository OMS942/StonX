"""Wspólne elementy skryptów napastnika: log zdarzeń i statystyk w $STONX_RUN_DIR, zatrzymanie po SIGTERM."""
import sys

# Mininet/VM z locale C: polskie znaki w print/info -> UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

import csv
import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # protocol, security

import protocol   # noqa: E402
import security   # noqa: E402

RUN_DIR = Path(os.environ.get("STONX_RUN_DIR", ".")).resolve()
SERVER_IP = os.environ.get("STONX_SERVER_IP", "10.0.0.250")
TCP_PORT = 5001
MCAST_GRP = "239.255.0.1"
FEED_PORT = 5000
LOOT_FILE = RUN_DIR / "attack_loot.json"   # to, co zdobył podsłuch (np. klucz feedu) - dla ataków łańcuchowych


class Attack:
    def __init__(self, name):
        self.name = name
        self.running = True
        self.stats = {"attack": name, "start_wall": time.time()}
        self.lock = threading.Lock()
        self.events = []
        self.t0 = time.monotonic_ns()
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        if os.environ.get("STONX_ATTACK_DURATION"):   # testy lokalne (Windows nie ma SIGTERM dla procesu)
            threading.Timer(float(os.environ["STONX_ATTACK_DURATION"]), self.stop).start()

    def stop(self, *_):
        self.running = False

    def inc(self, key, n=1):
        with self.lock:
            self.stats[key] = self.stats.get(key, 0) + n

    def event(self, kind, detail=""):
        self.events.append((time.time(), time.monotonic_ns(), kind, detail))

    def save(self):
        self.stats["duration_s"] = (time.monotonic_ns() - self.t0) / 1e9
        # osobny plik na skrypt: przy ataku łańcuchowym (sniff + feed_forge) działają dwa naraz
        tag = self.name.split("_")[0]
        with open(RUN_DIR / f"attack_stats_{tag}.json", "w", encoding="utf-8") as f:
            json.dump(self.stats, f, indent=2)
        with open(RUN_DIR / f"attack_events_{tag}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["timestamp_wall", "timestamp_mono_ns", "event", "detail"])
            w.writerows(self.events)


def save_loot(**kw):
    loot = load_loot()
    loot.update(kw)
    tmp = LOOT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(loot), encoding="utf-8")
    tmp.replace(LOOT_FILE)


def load_loot():
    try:
        return json.loads(LOOT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def tcp_login(login, password, timeout=5.0):
    """Logowanie zwykłym protokołem StonX (napastnik z prawdziwym kontem). Zwraca gniazdo i odebrane wiadomości."""
    src = os.environ.get("STONX_ATTACK_SRC")   # testy lokalne: inny adres 127.0.0.x niż klienci
    sock = socket.create_connection((SERVER_IP, TCP_PORT), timeout=timeout,
                                    source_address=(src, 0) if src else None)
    if security.TLS:
        sock = security.client_context().wrap_socket(sock, server_hostname=security.SERVER_NAME)
    sock.sendall(protocol.pack_login_req(login, password))
    return sock


def read_messages(sock, until_type=None, timeout=5.0):
    """Czyta ramki StonX do napotkania until_type (albo timeoutu). Zwraca listę (typ, payload)."""
    sock.settimeout(timeout)
    out = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hdr = protocol.recv_exact(sock, 5)
        if not hdr:
            break
        m_type, m_len = protocol.unpack_header(hdr)
        payload = protocol.recv_exact(sock, m_len) if m_len else b""
        if payload is None:
            break
        out.append((m_type, bytes(payload)))
        if m_type == until_type:
            break
    return out
