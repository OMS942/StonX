#!/usr/bin/env python3
"""Serie eksperymentów bezpieczeństwa (S1-S4): atak -> skutek -> obrona -> koszt obrony.

    sudo python runner_sec.py --series S1 --reps 3
    python runner_sec.py --series all --dry-run

Ataki (run_experiment.ATTACKS) startują z hosta hA po --attack-start s;
obrony: --tls, --pw-hash, --feed-auth, --rudp-auth, --rate-limit, --detect. Przed nocą: python smoke_sec.py.
Ed25519 wymaga pakietu cryptography w venv (pip install cryptography).
"""
import sys

# Mininet/VM z locale C: polskie znaki w print/info -> UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

import argparse
import itertools

from runner import run_tests

RESULTS_ROOT = "results_sec"
DURATION = 60
RUN_OVERHEAD_S = 20

COMMON = dict(order_freq=0.1, duration=DURATION, bw=10, loss=0, queue=100, snap_freq=2, snap_limit=10000)


def S1():
    """Podsłuch: bez TLS wyciekają hasła, zlecenia i saldo; z TLS zostaje wyciek salda w snapshotach RUDP (C2).
    Koszt TLS + scrypt: handshake, czas logowania, RTT zleceń, CPU - przy RTT 20 i 100 ms."""
    for tls, v in itertools.product([False, True], ["A", "C2"]):
        yield dict(num_clients=5, delay="10ms", variant=v, attack="sniff", attack_start=10, tls=tls, pw_hash=tls)
    for tls, delay, clients in itertools.product([False, True], ["10ms", "50ms"], [5, 20]):
        yield dict(num_clients=clients, delay=delay, variant="A", tls=tls, pw_hash=tls)


def S2():
    """Fałszowanie feedu: obcy napastnik vs złośliwy klient x brak / HMAC / Ed25519 (TLS włączony),
    atak łańcuchowy podsłuch -> klucz HMAC -> fałszerstwo (z TLS i bez), koszt znaczników przy 20 klientach."""
    for auth, attack in itertools.product(["none", "hmac", "ed25519"], ["forge_out", "forge_in"]):
        yield dict(num_clients=5, delay="10ms", variant="A", attack=attack, attack_start=20, tls=True,
                   feed_auth=auth)
    for tls in [False, True]:
        yield dict(num_clients=5, delay="10ms", variant="A", attack="forge_sniffed", attack_start=20, tls=tls,
                   feed_auth="hmac")
    for auth in ["none", "hmac", "ed25519"]:
        yield dict(num_clients=20, delay="10ms", variant="A", tls=True, feed_auth=auth)


def S3():
    """Ataki na RUDP. ack_spoof: napastnik na ścieżce potwierdza chunki za klienta -> przy stratach snapshoty
    się nie kompletują. optack: złośliwy klient potwierdza chunki przed odbiorem -> serwer nie widzi strat,
    okno rośnie do maksimum i zapycha kolejkę uczciwym klientom. Obrona: --rudp-auth (nonce + HMAC ACK)."""
    for auth in [False, True]:
        yield dict(num_clients=5, delay="10ms", loss=2, variant="C2", attack="ack_spoof", attack_start=15,
                   tls=True, rudp_auth=auth)
    for v in ["C", "C2"]:
        base = dict(num_clients=5, delay="10ms", variant=v, queue=1000, snap_limit=50000, snap_freq=10,
                    tls=True)
        yield dict(base)
        for auth in [False, True]:
            yield dict(base, attack="optack", attack_start=20, rudp_auth=auth)


def S4():
    """Dostępność: zalew (4 połączenia bez limitu), zalew rozłożony (100 połączeń x 40/s, każde pod limitem
    50/s), brute force haseł ze scrypt. Obrony: brak / token bucket / token bucket + detektor CUSUM z banem.
    Bez ataku z detektorem: fałszywe alarmy na ruchu normalnym (10 i 20 klientów)."""
    for attack, (rl, det) in itertools.product(["flood", "multiconn", "bruteforce"],
                                               [(False, False), (True, False), (True, True)]):
        yield dict(num_clients=10, delay="10ms", variant="A", attack=attack, attack_start=20, pw_hash=True,
                   rate_limit=rl, detect=det, detect_zmax="inf" if det else None)
    for clients in [10, 20]:
        yield dict(num_clients=clients, delay="10ms", variant="A", pw_hash=True, rate_limit=True, detect=True,
                   detect_zmax="inf")


def R():
    """Seria uzupełniająca (po nocy 23.11): przy snap_freq=2 i 20 klientach snapshoty (~200 KB) dają ~16 Mb/s
    na łączu 10 Mb/s -> łącze zapchane już bez obron, koszt TLS/HMAC niewidoczny. Tu snapshoty co 10 s:
    koszt TLS + scrypt przy 5/20/40 klientach (RTT 20 ms) i 20 klientach (RTT 100 ms), koszt znaczników feedu
    przy 20 klientach, fałszywe bany detektora bez ataku (10 i 20 klientów, ruch normalny bez zatoru)."""
    base = dict(variant="A", snap_freq=10)
    for clients, tls in itertools.product([5, 20, 40], [False, True]):
        yield dict(base, num_clients=clients, delay="10ms", tls=tls, pw_hash=tls)
    for tls in [False, True]:
        yield dict(base, num_clients=20, delay="50ms", tls=tls, pw_hash=tls)
    for auth in ["none", "hmac", "ed25519"]:
        yield dict(base, num_clients=20, delay="10ms", tls=True, feed_auth=auth)
    for clients in [10, 20]:
        yield dict(base, num_clients=clients, delay="10ms", pw_hash=True, rate_limit=True, detect=True,
                   detect_zmax="inf")


def S4b():
    """Poprawka detektora: limit wkładu jednego okna CUSUM (z <= zmax). Pierwotny detektor (zmax=inf) banował
    uczciwych klientów przy zapchanym łączu (20 klientów, snapshoty co 2 s), bo po zatorze TCP oddaje zaległe
    zlecenia naraz. Tu: te same ataki co w S4 z token bucket + detektorem dla zmax 3 i 4 (czas wykrycia) oraz
    ruch bez ataku, 10 i 20 klientów, dla zmax inf/4/3 (fałszywe bany). Wyniki zmax=inf z atakiem: seria S4."""
    for attack, zmax in itertools.product(["flood", "multiconn", "bruteforce"], ["4", "3"]):
        yield dict(num_clients=10, delay="10ms", variant="A", attack=attack, attack_start=20, pw_hash=True,
                   rate_limit=True, detect=True, detect_zmax=zmax)
    for clients, zmax in itertools.product([10, 20], ["inf", "4", "3"]):
        yield dict(num_clients=clients, delay="10ms", variant="A", pw_hash=True, rate_limit=True, detect=True,
                   detect_zmax=zmax)


def S5():
    """Poufność snapshotów RUDP: chunki szyfrowane AES-128-GCM kluczem transferu (--rudp-enc).
    Podsłuch (TLS na TCP) dla RUDP bez obrony / z uwierzytelnionymi ACK / z szyfrowaniem - czy saldo wycieka.
    Koszt i zgodność z FEC przy 2% strat: D (FEC K=8) bez obrony, z --rudp-auth (FEC wyłączony) i z --rudp-enc
    (FEC działa po szyfrogramie) oraz C2 z --rudp-enc (szyfrowanie bez FEC). Optimistic ACK przy --rudp-enc."""
    for sec in [{}, {"rudp_auth": True}, {"rudp_enc": True}]:
        yield dict(num_clients=5, delay="10ms", variant="C2", attack="sniff", attack_start=10, tls=True, **sec)
    for variant, sec in [("D", {}), ("D", {"rudp_auth": True}), ("D", {"rudp_enc": True}), ("C2", {"rudp_enc": True})]:
        yield dict(num_clients=5, delay="10ms", loss=2, variant=variant, tls=True, **sec)
    yield dict(num_clients=5, delay="10ms", variant="C", queue=1000, snap_limit=50000, snap_freq=10, tls=True,
               attack="optack", attack_start=20, rudp_enc=True)


SERIES = {f.__name__: f for f in (S1, S2, S3, S4, S4b, S5, R)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--series", default="S1", help="S1..S4, S4b (poprawka detektora), S5 (szyfrowanie RUDP), R (uzupełniająca), lista po przecinku albo 'all' (= S1..S4)")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=RESULTS_ROOT)
    args = ap.parse_args()

    names = ["S1", "S2", "S3", "S4"] if args.series == "all" else args.series.split(",")
    total = 0
    for name in names:
        configs = list(SERIES[name]())
        total += len(configs) * args.reps
        print(f"# {name}: {len(configs)} konfiguracji x {args.reps} powt. - {SERIES[name].__doc__}")
        for cfg in configs:
            if args.dry_run:
                print("   ", cfg)
            else:
                run_tests(**{**COMMON, **cfg}, num_runs=args.reps, results_root=f"{args.out}/{name}")
    print(f"# razem {total} przebiegów, ~{total * (DURATION + RUN_OVERHEAD_S) / 3600:.1f} h")


if __name__ == "__main__":
    main()
