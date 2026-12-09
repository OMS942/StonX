"""Metryki części bezpieczeństwa do metrics.csv: skuteczność ataku i koszt obrony.

  sec_*   liczniki serwera (server_stats.json): handshake TLS, logowania, narzut znaczników feedu
  atk_*   statystyki napastnika (attack_stats.json)
  cli_*   po stronie klientów: czas handshake'u TLS, odrzucone pakiety feedu, przyjęte sfałszowane ticki
"""
import sys

# Mininet/VM z locale C: polskie znaki w print/info -> UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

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
    """Scala attack_stats_*.json (np. sniff + feed: podsłuch i fałszerz w jednym przebiegu)."""
    st = {}
    for p in sorted(Path(run_dir).glob("attack_stats*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "attack" in st and "attack" in d:
            d["attack"] = f"{st['attack']}+{d['attack']}"
        st.update(d)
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
                d = e.get("detail") or ""
                first[key] = d[2:] if d.startswith("p=") else d

    out = {
        "cli_tls_handshake_ms_mean": statistics.fmean(tls) if tls else None,
        "cli_tls_handshake_ms_p95": _p(tls, 95),
        "cli_feed_rejected": rejected,
        "cli_snap_auth_fail": sum(1 for e in events if e.get("event") == "snap_auth_fail"),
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


ATTACKER_IP = "10.0.0.240"


def phase_summary(run_dir, events):
    """Ofiary: RTT zleceń i snapshoty przed atakiem i w trakcie (granica z attack_start.txt)."""
    try:
        t_atk = float((Path(run_dir) / "attack_start.txt").read_text().strip())
    except (OSError, ValueError):
        return ban_summary(run_dir, None)   # bez ataku: tylko fałszywe bany detektora
    rtt = {"pre": [], "atk": []}
    cnt = {f"{k}_{ph}": 0 for k in ("order_timeouts", "snap_ok", "snap_abandoned", "snap_timeouts")
           for ph in ("pre", "atk")}
    for e in events:
        t = _num(e.get("timestamp_wall"))
        if t is None:
            continue
        ph = "atk" if t >= t_atk else "pre"
        ev, mt = e.get("event"), e.get("message_type")
        if ev == "receive" and mt == "order_resp":
            x = _num(e.get("rtt_ms"))
            if x is not None:
                rtt[ph].append(x)
        elif ev == "timeout" and mt == "order_req":
            cnt[f"order_timeouts_{ph}"] += 1
        elif ev == "receive" and mt == "snapshot_resp" and "kind=full" in (e.get("detail") or ""):
            cnt[f"snap_ok_{ph}"] += 1
        elif ev == "snap_abandoned":
            cnt[f"snap_abandoned_{ph}"] += 1
        elif ev == "timeout" and mt == "snapshot_req":
            cnt[f"snap_timeouts_{ph}"] += 1
    out = {f"cli_{k}": v for k, v in cnt.items()}
    for ph, xs in rtt.items():
        out[f"cli_order_rtt_p50_{ph}"] = _p(xs, 50)
        out[f"cli_order_rtt_p99_{ph}"] = _p(xs, 99)
        out[f"cli_orders_{ph}"] = len(xs)
    out["attack_start_wall"] = t_atk

    out.update(ban_summary(run_dir, t_atk))
    return out


def ban_summary(run_dir, t_atk):
    """Bany detektora; t_atk=None -> przebieg bez ataku, każdy ban jest fałszywy."""
    bans = Path(run_dir) / "security_bans.csv"
    if not bans.exists():
        return {}
    with open(bans, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    false = [r for r in rows if r["ip"] != ATTACKER_IP]
    out = {"det_false_bans": len(false), "det_false_banned_ips": len({r["ip"] for r in false})}
    if t_atk is not None:
        atk = [float(r["timestamp_wall"]) for r in rows if r["ip"] == ATTACKER_IP]
        out["det_attacker_banned"] = int(bool(atk))
        out["det_delay_s"] = min(atk) - t_atk if atk else None
        out["det_feature"] = next((r["feature"] for r in rows if r["ip"] == ATTACKER_IP), "")
    return out


def cwnd_by_role(run_dir):
    path = Path(run_dir) / "cwnd_trace.csv"
    if not path.exists():
        return {}
    att, hon = [], []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter=";"):
            w = _num(r.get("cwnd"))
            if w is not None:
                (att if r.get("peer") == ATTACKER_IP else hon).append(w)
    return {"atk_cwnd_max": max(att) if att else None, "atk_cwnd_mean": statistics.fmean(att) if att else None,
            "honest_cwnd_max": max(hon) if hon else None}


def run_summary(run_dir, events):
    out = server_summary(run_dir)
    out.update(attack_summary(run_dir))
    out.update(client_summary(run_dir, events))
    out.update(phase_summary(run_dir, events))
    out.update(cwnd_by_role(run_dir))
    return out


if __name__ == "__main__":
    import sys
    rd = Path(sys.argv[1])
    evs = []
    for p in sorted(rd.glob("*_events.csv")):
        if p.name in ("server_events.csv", "hA_events.csv", "attack_events.csv"):
            continue
        with open(p, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter=";"):
                row["_client"] = p.stem
                evs.append(row)
    for k, v in run_summary(rd, evs).items():
        print(f"{k:32s} {v}")
