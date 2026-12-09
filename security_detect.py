"""S4 - detektor anomalii ruchu per adres IP (klasyczny, statystyczny) z automatycznym banem.

Cechy liczone w oknie WINDOW_S dla każdego IP:
  orders      zlecenia (łącznie ze wszystkich połączeń z tego IP)
  conns       nowe połączenia TCP
  login_fail  nieudane logowania
Profil normalny (średnia i odchylenie każdej cechy) jest uczony przez pierwsze WARMUP_S sekund na ruchu
wszystkich klientów, potem zamrażany (uczenie w trakcie ataku pozwoliłoby napastnikowi "przesunąć" normę).

Dla każdej cechy jednostronny CUSUM (Page, 1954) na wyniku standaryzowanym z = (x - mu) / sigma:
  S = max(0, S + z - K);  alarm, gdy S > H
Małe ale trwałe przesunięcie (np. 3x normalna liczba zleceń rozłożona na wiele połączeń - każde pod limitem
token bucket) kumuluje się w ciągu kilku okien.

Wkład jednego okna jest ograniczony: z <= ZMAX (STONX_DETECT_ZMAX, domyślnie 4, "inf" = wersja pierwotna).
Bez limitu pojedynczy skok przekraczał H od razu, co przy zapchanym łączu dawało fałszywe bany: po zatorze
TCP oddaje zaległe zlecenia uczciwego klienta naraz (do ~250 w jednym oknie). Z limitem ban wymaga podwyższonej
wartości przez co najmniej ceil(H / (ZMAX - K)) okien z rzędu (ZMAX=4, K=1, H=8: 3 okna = 1,5 s; ZMAX=3: 5 okien = 2,5 s), więc
jednorazowy skok po zatorze nie wystarcza, a trwały zalew nadal jest wykrywany - wolniej.
"""
import csv
import os
import threading
import time
from collections import defaultdict
from pathlib import Path

WINDOW_S = float(os.environ.get("STONX_DETECT_WINDOW", 0.5))
WARMUP_S = float(os.environ.get("STONX_DETECT_WARMUP", 8.0))
K = float(os.environ.get("STONX_DETECT_K", 1.0))       # tolerancja (w odchyleniach) zanim S zacznie rosnąć
H = float(os.environ.get("STONX_DETECT_H", 8.0))       # próg alarmu
BAN_S = float(os.environ.get("STONX_DETECT_BAN", 60.0))
ZMAX = float(os.environ.get("STONX_DETECT_ZMAX", 4.0))   # górny limit z w jednym oknie; inf = bez limitu
FEATURES = ("orders", "conns", "login_fail")


class Detector:
    def __init__(self, run_dir, on_ban=None):
        self.lock = threading.Lock()
        self.counts = defaultdict(lambda: dict.fromkeys(FEATURES, 0))   # bieżące okno
        self.known = set()                     # IP widziane kiedykolwiek (okno z zerami też jest próbką)
        self.cusum = defaultdict(lambda: dict.fromkeys(FEATURES, 0.0))
        self.samples = {f: [] for f in FEATURES}
        self.profile = None                    # f -> (mu, sigma)
        self.banned = {}                       # ip -> czas końca bana
        self.on_ban = on_ban
        self.t0 = time.monotonic()
        self.bans_file = Path(run_dir) / "security_bans.csv"
        with open(self.bans_file, "w", newline="", encoding="utf-8") as f:
            csv.writer(f, delimiter=";").writerow(
                ["timestamp_wall", "timestamp_mono_ns", "ip", "feature", "value", "cusum", "mu", "sigma"])
        self.stats = {"sec_detect_windows": 0, "sec_bans": 0, "sec_detect_zmax": ZMAX if ZMAX != float("inf") else -1}
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, ip, feature, n=1):
        with self.lock:
            self.counts[ip][feature] += n
            self.known.add(ip)

    def is_banned(self, ip):
        until = self.banned.get(ip)
        return until is not None and time.monotonic() < until

    def _fit(self):
        prof = {}
        for f, xs in self.samples.items():
            n = len(xs) or 1
            mu = sum(xs) / n
            sd = (sum((x - mu) ** 2 for x in xs) / n) ** 0.5
            # dolna granica sigma: bez niej cecha zawsze równa 0 (login_fail) dawałaby z = inf przy 1 błędzie,
            # a krótkie zatory TCP (bot nadrabia zlecenia seriami) - fałszywe alarmy
            prof[f] = (mu, max(sd, 0.5 * mu, 1.0))
        return prof

    def _loop(self):
        while True:
            time.sleep(WINDOW_S)
            with self.lock:
                window = {ip: self.counts.get(ip, dict.fromkeys(FEATURES, 0)) for ip in self.known}
                self.counts.clear()
            self.stats["sec_detect_windows"] += 1
            if self.profile is None:
                if time.monotonic() - self.t0 < WARMUP_S:
                    for c in window.values():
                        for f in FEATURES:
                            self.samples[f].append(c[f])
                    continue
                self.profile = self._fit()
                self.stats.update({f"sec_detect_mu_{f}": round(m, 3) for f, (m, _) in self.profile.items()})
            for ip, c in window.items():
                if self.is_banned(ip):
                    continue
                s = self.cusum[ip]
                for f in FEATURES:
                    mu, sigma = self.profile[f]
                    z = min((c[f] - mu) / sigma, ZMAX)
                    s[f] = max(0.0, s[f] + z - K)
                    if s[f] > H:
                        self._ban(ip, f, c[f], s[f], mu, sigma)
                        break

    def _ban(self, ip, feature, value, score, mu, sigma):
        self.banned[ip] = time.monotonic() + BAN_S
        self.cusum[ip] = dict.fromkeys(FEATURES, 0.0)
        self.stats["sec_bans"] += 1
        with open(self.bans_file, "a", newline="", encoding="utf-8") as f:
            csv.writer(f, delimiter=";").writerow(
                [f"{time.time():.6f}", time.monotonic_ns(), ip, feature, value, f"{score:.2f}",
                 f"{mu:.3f}", f"{sigma:.3f}"])
        if self.on_ban:
            self.on_ban(ip, feature)
