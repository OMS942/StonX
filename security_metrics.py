"""Metryki części bezpieczeństwa do metrics.csv: skuteczność ataku i koszt obrony.

  sec_*   liczniki serwera (server_stats.json): handshake TLS, logowania, narzut znaczników feedu
  atk_*   statystyki napastnika (attack_stats.json)
  cli_*   po stronie klientów: czas handshake'u TLS, odrzucone pakiety feedu, przyjęte sfałszowane ticki
"""
import csv
import json
import statistics
from pathlib import Path


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _p(values, q):
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q / 100 * (len(v) - 1))))]


def server_summary(run_dir):
    try:
        st = json.loads((Path(run_dir) / "server_stats.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {k: v for k, v in st.items() if k.startswith("sec_")}
    if st.get("sec_tls_handshakes"):
        out["sec_tls_handshake_ms_mean"] = st["sec_tls_handshake_ms_total"] / st["sec_tls_handshakes"]
    n_login = (st.get("sec_login_ok") or 0) + (st.get("sec_login_failed") or 0)
    if n_login:
        out["sec_login_ms_mean"] = st["sec_login_ms_total"] / n_login
    feed = st.get("udp_feed_bytes_sent") or 0
    if feed and st.get("sec_feed_auth_bytes"):
        out["sec_feed_auth_overhead"] = st["sec_feed_auth_bytes"] / (feed - st["sec_feed_auth_bytes"])
    return out


def attack_summary(run_dir):
    try:
        st = json.loads((Path(run_dir) / "attack_stats.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {f"atk_{k}": (";".join(v) if isinstance(v, list) else v) for k, v in st.items()}


def client_summary(run_dir, events):
    tls = [_num(e.get("rtt_ms")) for e in events
           if e.get("event") == "tls_handshake" and "channel=main" in (e.get("detail") or "")]
    tls = [x for x in tls if x is not None]
    rejected = sum(1 for e in events if e.get("event") == "feed_rejected")

    # pierwszy przyjęty tick dla każdego seq (u klienta kolejny o tym samym seq to duplikat)
    first = {}
    for e in events:
        if e.get("event") == "receive" and e.get("message_type") == "price_update":
            key = (e.get("_client"), e.get("sequence"))
            if key not in first:
                first[key] = (e.get("detail") or "").removeprefix("p=")

    out = {
        "cli_tls_handshake_ms_mean": statistics.fmean(tls) if tls else None,
        "cli_tls_handshake_ms_p95": _p(tls, 95),
        "cli_feed_rejected": rejected,
        "cli_feed_accepted": len(first),
    }

    forged_file = Path(run_dir) / "attack_forged.csv"
    if forged_file.exists():
        with open(forged_file, newline="", encoding="utf-8") as f:
            forged = {(r["seq"], f"{float(r['price']):.6f}") for r in csv.DictReader(f, delimiter=";")}
        clients = {c for c, _ in first}
        hit = sum(1 for (c, seq), p in first.items() if (seq, p) in forged)
        out["cli_forged_accepted"] = hit
        # udział sfałszowanych ticków, które przyjęli klienci (1.0 = przejęty cały strumień od startu ataku)
        out["cli_forged_accept_rate"] = hit / (len(forged) * len(clients)) if forged and clients else None
    return out


def run_summary(run_dir, events):
    out = server_summary(run_dir)
    out.update(attack_summary(run_dir))
    out.update(client_summary(run_dir, events))
    return out


if __name__ == "__main__":
    import sys
    rd = Path(sys.argv[1])
    evs = []
    for p in sorted(rd.glob("*_events.csv")):
        if p.name == "server_events.csv":
            continue
        with open(p, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter=";"):
                row["_client"] = p.stem
                evs.append(row)
    for k, v in run_summary(rd, evs).items():
        print(f"{k:32s} {v}")
