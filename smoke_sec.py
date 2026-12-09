#!/usr/bin/env python3
"""Szybki test części bezpieczeństwa w Mininecie PRZED puszczeniem serii na noc (~12 min).

    sudo python smoke_sec.py              # wszystkie przypadki
    sudo python smoke_sec.py S3 S4        # tylko wybrane tematy

Każdy przypadek to krótki przebieg run_experiment.py (30 s, atak od 10 s) i sprawdzenie w metrics.csv,
czy atak zadziałał bez obrony i czy obrona go zatrzymała. Wyniki w smoke_sec/<przypadek>/.
"""
import sys

# Mininet/VM z locale C: polskie znaki w print/info -> UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

import csv
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT = BASE / "smoke_sec"
COMMON = ["--num-clients", "3", "--duration", "30", "--attack-start", "10", "--bw", "10", "--delay", "10ms"]


def f(row, key):
    try:
        return float(row.get(key) or 0)
    except ValueError:
        return 0.0


# (temat, nazwa, argumenty, [(opis, warunek)])
CASES = [
    ("S1", "sniff_plain", ["--attack", "sniff"],
     [("hasło przechwycone", lambda r: f(r, "atk_creds_captured") > 0)]),
    ("S1", "sniff_tls", ["--attack", "sniff", "--tls", "--pw-hash"],
     [("brak hasła w ruchu", lambda r: f(r, "atk_creds_captured") == 0),
      ("widać rekordy TLS", lambda r: f(r, "atk_tls_records") > 0),
      ("handshake TLS u klientów", lambda r: f(r, "cli_tls_handshake_ms_mean") > 0)]),
    ("S1", "sniff_tls_rudp", ["--attack", "sniff", "--tls", "--variant", "C2"],
     [("saldo wycieka ze snapshotu RUDP", lambda r: f(r, "atk_balance_leaks") > 0)]),
    ("S5", "sniff_tls_rudp_enc", ["--attack", "sniff", "--tls", "--variant", "C2", "--rudp-enc"],
     [("brak salda w podsłuchu RUDP", lambda r: f(r, "atk_balance_leaks") == 0),
      ("chunki nieczytelne", lambda r: f(r, "atk_rudp_opaque_chunks") > 0),
      ("snapshoty dochodzą", lambda r: f(r, "cli_snap_ok_atk") > 0)]),
    ("S5", "enc_fec", ["--variant", "D", "--loss", "2", "--tls", "--rudp-enc"],
     [("FEC odtwarza chunki mimo szyfrowania", lambda r: f(r, "rudp_fec_acks") > 0),
      ("ACK nie odrzucane", lambda r: f(r, "sec_rudp_ack_rejected") == 0),
      ("brak błędów GCM", lambda r: f(r, "cli_snap_auth_fail") == 0)]),
    ("S2", "forge_none", ["--attack", "forge_out"],
     [("fałszywe ceny przyjęte", lambda r: f(r, "cli_forged_accept_rate") > 0.8)]),
    ("S2", "forge_hmac_out", ["--attack", "forge_out", "--tls", "--feed-auth", "hmac"],
     [("fałszywe odrzucone", lambda r: f(r, "cli_forged_accept_rate") == 0 and f(r, "cli_feed_rejected") > 0)]),
    ("S2", "forge_hmac_in", ["--attack", "forge_in", "--tls", "--feed-auth", "hmac"],
     [("insider z kluczem HMAC przechodzi", lambda r: f(r, "cli_forged_accept_rate") > 0.8)]),
    ("S2", "forge_ed_in", ["--attack", "forge_in", "--tls", "--feed-auth", "ed25519"],
     [("Ed25519 zatrzymuje insidera", lambda r: f(r, "cli_forged_accept_rate") == 0 and f(r, "cli_feed_rejected") > 0)]),
    ("S2", "forge_sniffed", ["--attack", "forge_sniffed", "--feed-auth", "hmac"],
     [("klucz z podsłuchu (bez TLS)", lambda r: f(r, "atk_key_obtained") == 1),
      ("fałszywe przyjęte", lambda r: f(r, "cli_forged_accept_rate") > 0.5)]),
    ("S3", "ackspoof", ["--attack", "ack_spoof", "--variant", "C2", "--loss", "2", "--tls"],
     [("ACK podrabiane", lambda r: f(r, "atk_acks_spoofed") > 0),
      ("snapshoty niekompletne", lambda r: f(r, "cli_snap_abandoned_atk") + f(r, "cli_snap_timeouts_atk") > 0)]),
    ("S3", "ackspoof_auth", ["--attack", "ack_spoof", "--variant", "C2", "--loss", "2", "--tls", "--rudp-auth"],
     [("ACK odrzucone", lambda r: f(r, "sec_rudp_ack_rejected") > 0),
      ("snapshoty dochodzą", lambda r: f(r, "cli_snap_ok_atk") > 0)]),
    ("S3", "optack", ["--attack", "optack", "--variant", "C", "--queue", "1000", "--snap-limit", "50000",
                      "--snap_freq", "10", "--tls"],
     [("okno złośliwego klienta zarejestrowane", lambda r: f(r, "atk_cwnd_max") > 0)]),
    ("S3", "optack_auth", ["--attack", "optack", "--variant", "C", "--queue", "1000", "--snap-limit", "50000",
                           "--snap_freq", "10", "--tls", "--rudp-auth"],
     [("przedwczesne ACK odrzucone", lambda r: f(r, "sec_rudp_ack_rejected") > 0)]),
    ("S4", "flood", ["--attack", "flood"],
     [("zalew dociera", lambda r: f(r, "atk_order_resps") > 1000)]),
    ("S4", "flood_det", ["--attack", "multiconn", "--rate-limit", "--detect"],
     [("napastnik zbanowany", lambda r: f(r, "det_attacker_banned") == 1),
      ("brak fałszywych banów", lambda r: f(r, "det_false_bans") == 0)]),
    ("S4", "brute_rl", ["--attack", "bruteforce", "--pw-hash", "--rate-limit"],
     [("próby dławione", lambda r: f(r, "sec_login_throttled") > 0),
      ("hasło nie złamane", lambda r: f(r, "atk_cracked") == 0)]),
]


def main():
    want = set(sys.argv[1:])
    results = []
    for topic, name, args, checks in CASES:
        if want and topic not in want:
            continue
        rd = OUT / name
        print(f"\n### {topic} {name}: {' '.join(args)}", flush=True)
        subprocess.run([sys.executable, str(BASE / "run_experiment.py"), *COMMON, *args, "--output-dir", str(rd)],
                       cwd=BASE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with open(rd / "metrics.csv", newline="", encoding="utf-8") as fh:
                row = next(csv.DictReader(fh, delimiter=";"))
        except (OSError, StopIteration):
            results.append((topic, name, "brak metrics.csv", False))
            print("   FAIL brak metrics.csv - zobacz logi w", rd)
            continue
        for desc, cond in checks:
            ok = bool(cond(row))
            results.append((topic, name, desc, ok))
            print(f"   {'OK  ' if ok else 'FAIL'} {desc}")
        keys = [k for k in row if k.startswith(("atk_", "cli_forged", "cli_feed", "cli_snap_", "det_", "sec_rudp_ack",
                                                 "sec_login_thr", "sec_orders_rate", "cli_order_rtt_p99"))]
        print("   " + ", ".join(f"{k}={row[k]}" for k in keys if row[k] not in ("", "0", "0.0"))[:600])

    bad = [r for r in results if not r[3]]
    print(f"\n=== {len(results) - len(bad)}/{len(results)} OK ===")
    for topic, name, desc, _ in bad:
        print(f"FAIL {topic} {name}: {desc}  (logi: smoke_sec/{name}/)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
