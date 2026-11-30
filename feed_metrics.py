#!/usr/bin/env python3
"""Metryki strumienia cen (seria F: brak naprawy / NACK / FEC przez powtórzenie / FEC XOR).

Z serwera (server_stats.json): bajty feedu na tick i narzut FEC liczony osobno od danych użytecznych.
Z klientów (*_events.csv, zdarzenia tick_delivered / fec_recovered / feed_gap_detected / snapshot NACK):
  - feed_ticks_expected   ticki, które klient powinien dostać (od pierwszego do ostatniego dostarczonego),
  - feed_unrepaired_pct   ticki, które nigdy nie trafiły do aplikacji (strata rezydualna),
  - feed_fec_recovered    ticki odtworzone z FEC (bez udziału serwera),
  - feed_nack_*           żądania uzupełnienia luk i ich koszt (bajty odpowiedzi, RTT),
  - feed_age_p50/p95/p99  wiek ticka w chwili wydania aplikacji = czas od wygenerowania na serwerze
                          (wspólny zegar hostów w Mininecie); osobno dla ticków naprawionych.
Pomijamy start klienta: pierwsze WARMUP_S sekund od pierwszego zdarzenia ORAZ SETTLE_S sekund od pierwszego
dostarczonego ticka. Przy stratach logowanie po TCP potrafi trwać kilka sekund (retransmisje), a ticki zebrane w tym
czasie są wydawane naraz po snapshocie startowym - ich wiek mierzy logowanie, a nie naprawę strat.

    python feed_metrics.py <run_dir>
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

WARMUP_S = 5.0
SETTLE_S = 2.0
TICK_BYTES = 30   # datagram z jednym tickiem: nagłówek 5 B + ST_PRICE_UPDATE 25 B


def _pct(values, p):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p / 100.0
    lo = int(k)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def _mean(values):
    return sum(values) / len(values) if values else None


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def server_part(run_dir):
    try:
        st = json.loads((Path(run_dir) / "server_stats.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    ticks = st.get("price_updates_sent") or 0
    fec = st.get("feed_fec_bytes") or 0
    out = {
        "feed_fec_mode": st.get("feed_fec", ""),
        "feed_ticks_sent": ticks,
        "feed_bytes_sent": st.get("udp_feed_bytes_sent"),
        "feed_fec_bytes": fec,
        "feed_parity_sent": st.get("feed_parity_sent"),
    }
    if ticks:
        out["feed_bytes_per_tick"] = (st.get("udp_feed_bytes_sent") or 0) / ticks
        out["feed_fec_overhead_pct"] = 100.0 * fec / (ticks * TICK_BYTES)
    return out


def client_part(events):
    by_client = defaultdict(list)
    for row in events:
        by_client[row.get("_client", "?")].append(row)

    expected = delivered = recovered = gaps = gap_ticks = unrecoverable = 0
    nack_req = nack_bytes = 0
    nack_rtt, age_all, age_fec, age_nack = [], [], [], []

    for rows in by_client.values():
        ts_all = [_float(r.get("timestamp_wall")) or 0 for r in rows]
        ts_deliv = [_float(r.get("timestamp_wall")) or 0 for r in rows if r.get("event") == "tick_delivered"]
        start = max(min(ts_all) + WARMUP_S, (min(ts_deliv) + SETTLE_S) if ts_deliv else 0) if rows else 0
        rec_seqs = set()
        seqs = set()
        ages = []
        for r in rows:
            ev = r.get("event")
            t = _float(r.get("timestamp_wall")) or 0
            if t < start:
                continue
            if ev == "fec_recovered":
                rec_seqs.add(r.get("sequence"))
            elif ev == "fec_unrecoverable":
                unrecoverable += 1
            elif ev == "feed_gap_detected":
                gaps += 1
                gap_ticks += int(_float(r.get("lost_packets")) or 0)
            elif ev == "send" and r.get("message_type") == "snapshot_req" and "kind=nack" in (r.get("detail") or ""):
                nack_req += 1
            elif ev == "receive" and r.get("message_type") == "snapshot_resp" \
                    and "kind=nack" in (r.get("detail") or ""):
                nack_bytes += int(_float(r.get("bytes")) or 0)
                if _float(r.get("rtt_ms")) is not None:
                    nack_rtt.append(_float(r.get("rtt_ms")))
            elif ev == "tick_delivered":
                seq = r.get("sequence")
                age = _float(r.get("detail"))
                seqs.add(int(seq))
                if age is None:
                    continue
                ages.append(age)
                if r.get("message_type") == "snapshot":
                    age_nack.append(age)
                elif seq in rec_seqs:
                    age_fec.append(age)
        recovered += len(rec_seqs)
        if seqs:
            expected += max(seqs) - min(seqs) + 1
            delivered += len(seqs)
        age_all += ages

    out = {
        "feed_ticks_expected": expected,
        "feed_ticks_delivered": delivered,
        "feed_unrepaired": expected - delivered,
        "feed_unrepaired_pct": 100.0 * (expected - delivered) / expected if expected else None,
        "feed_fec_recovered": recovered,
        "feed_fec_unrecoverable": unrecoverable,
        "feed_gaps": gaps,
        "feed_gap_ticks": gap_ticks,
        "feed_nack_requests": nack_req,
        "feed_nack_resp_bytes": nack_bytes,
        "feed_nack_rtt_mean_ms": _mean(nack_rtt),
        "feed_nack_rtt_p95_ms": _pct(nack_rtt, 95),
        "feed_age_mean_ms": _mean(age_all),
        "feed_age_p50_ms": _pct(age_all, 50),
        "feed_age_p95_ms": _pct(age_all, 95),
        "feed_age_p99_ms": _pct(age_all, 99),
        "feed_age_fec_mean_ms": _mean(age_fec),
        "feed_age_fec_p95_ms": _pct(age_fec, 95),
        "feed_age_nack_mean_ms": _mean(age_nack),
        "feed_age_nack_p95_ms": _pct(age_nack, 95),
        "feed_repaired_fec": len(age_fec),
        "feed_repaired_nack": len(age_nack),
    }
    # strata przed naprawą: odtworzone z FEC + luki widoczne dla aplikacji
    if expected:
        out["feed_raw_loss_pct"] = 100.0 * (recovered + gap_ticks) / expected
    return out


def run_summary(run_dir, events):
    out = server_part(run_dir)
    out.update(client_part(events))
    return out


def load_events(run_dir):
    """Zdarzenia klientów z *_events.csv katalogu przebiegu (do ponownego przeliczenia metryk)."""
    evs = []
    for p in sorted(Path(run_dir).glob("*_events.csv")):
        if p.name in ("server_events.csv", "hA_events.csv", "attack_events.csv"):
            continue
        with open(p, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter=";"):
                row["_client"] = p.stem
                evs.append(row)
    return evs


if __name__ == "__main__":
    rd = Path(sys.argv[1])
    for k, v in run_summary(rd, load_events(rd)).items():
        print(f"{k:28s} {v}")
