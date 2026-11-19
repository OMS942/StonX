"""Agregacja metryk snapshotów (TCP / RUDP) do jednej linii metrics.csv.

Niezależne od Minineta, żeby dało się sprawdzić lokalnie na gotowym katalogu przebiegu:
    python rudp_metrics.py results/<run_dir>
"""
import csv
import json
import re
import sys
from pathlib import Path


def percentile(values, p):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p / 100.0
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def mean(values):
    return sum(values) / len(values) if values else None


def parse_detail(detail):
    out = {}
    for part in (detail or "").split(";"):
        k, sep, v = part.partition("=")
        if sep:
            out[k] = v
    return out


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def rtt_stats(prefix, values):
    return {
        f"{prefix}_n": len(values),
        f"{prefix}_mean_ms": mean(values),
        f"{prefix}_p50_ms": percentile(values, 50),
        f"{prefix}_p95_ms": percentile(values, 95),
        f"{prefix}_p99_ms": percentile(values, 99),
        f"{prefix}_max_ms": max(values) if values else None,
    }


# ------------------------------------------------------------------ klient

def client_snapshot_summary(events):
    """events: wiersze *_events.csv (dict) z kluczem _client."""
    order_rtts, full_rtts, nack_rtts, goodputs, transfer_ms, transfer_gp = [], [], [], [], [], []
    kind_by_req = {}
    sums = dict(snap_dups=0, snap_dup_bytes=0, client_ack_bytes=0, fec_recovered=0,
                fec_multi_loss=0, client_parity_bytes=0)
    counts = dict(snap_full_completed=0, snap_nack_completed=0, snap_late=0,
                  snap_full_timeouts=0, snap_nack_timeouts=0, snap_abandoned=0, snap_dup_late=0,
                  order_timeouts=0)

    for row in events:
        if row.get("event") == "send" and row.get("message_type") == "snapshot_req":
            kind_by_req[(row["_client"], row.get("request_id"))] = parse_detail(row.get("detail")).get("kind", "full")

    for row in events:
        ev, mt = row.get("event"), row.get("message_type")
        rtt = _f(row.get("rtt_ms"))
        if ev == "receive" and mt == "order_resp" and rtt is not None:
            order_rtts.append(rtt)
        elif ev == "receive" and mt == "snapshot_resp":
            d = parse_detail(row.get("detail"))
            kind = d.get("kind") or "login"
            if d.get("late_after_timeout"):
                counts["snap_late"] += 1
            if kind == "full" and rtt is not None:
                counts["snap_full_completed"] += 1
                full_rtts.append(rtt)
                size = _f(row.get("bytes"))
                if size and rtt > 0:
                    goodputs.append(size * 8 / (rtt * 1000))          # Mb/s
                if d.get("transfer_ms") is not None:
                    transfer_ms.append(float(d["transfer_ms"]))
                    if size and float(d["transfer_ms"]) > 0:
                        transfer_gp.append(size * 8 / (float(d["transfer_ms"]) * 1000))
            elif kind == "nack" and rtt is not None:
                counts["snap_nack_completed"] += 1
                nack_rtts.append(rtt)
            for key, col in (("dups", "snap_dups"), ("dup_bytes", "snap_dup_bytes"),
                             ("ack_bytes", "client_ack_bytes"), ("fec_recovered", "fec_recovered"),
                             ("fec_multi_loss", "fec_multi_loss"), ("parity_bytes", "client_parity_bytes")):
                sums[col] += int(d.get(key) or 0)
        elif ev == "timeout" and mt == "snapshot_req":
            kind = kind_by_req.get((row["_client"], row.get("request_id")), "full")
            counts["snap_nack_timeouts" if kind == "nack" else "snap_full_timeouts"] += 1
        elif ev == "timeout" and mt == "order_req":
            counts["order_timeouts"] += 1
        elif ev == "snap_abandoned":
            counts["snap_abandoned"] += 1
        elif ev == "snap_dup_late":
            counts["snap_dup_late"] += 1

    out = {}
    out.update(rtt_stats("order_rtt", order_rtts))
    out.update(rtt_stats("snap_rtt", full_rtts))          # czas żądanie -> komplet (pełny snapshot)
    out.update({k: v for k, v in rtt_stats("snap_nack_rtt", nack_rtts).items() if not k.endswith("_n")})
    out["snap_goodput_mbps_mean"] = mean(goodputs)        # z snap_rtt: zawiera czekanie w kolejce żądań
    out["snap_transfer_goodput_mbps"] = mean(transfer_gp)  # tylko RUDP: sam transfer
    out["snap_transfer_ms_mean"] = mean(transfer_ms)       # tylko RUDP: 1. chunk -> komplet
    out["snap_transfer_ms_p95"] = percentile(transfer_ms, 95)
    out.update(counts)
    out.update(sums)
    return out


# ------------------------------------------------------------------ serwer

def server_rudp_summary(run_dir):
    path = Path(run_dir) / "server_stats.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out = {k: v for k, v in data.items() if k.startswith("rudp_") and isinstance(v, (int, float))}
    pay = out.get("rudp_payload_bytes") or 0
    if pay:
        data_b, retx_b = out.get("rudp_data_bytes", 0), out.get("rudp_retx_bytes", 0)
        ack_b, par_b = out.get("rudp_ack_bytes", 0), out.get("rudp_parity_bytes", 0)
        out["overhead_hdr"] = (data_b - pay) / pay          # nagłówki chunków
        out["overhead_retx"] = retx_b / pay
        out["overhead_ack"] = ack_b / pay
        out["overhead_fec"] = par_b / pay
        out["overhead_total"] = (data_b + retx_b + ack_b + par_b - pay) / pay
    return out


def cwnd_summary(run_dir):
    path = Path(run_dir) / "cwnd_trace.csv"
    if not path.exists():
        return {}
    cwnd, events = [], {"timeout": 0, "fast_retx": 0}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter=";"):
            c = _f(row.get("cwnd"))
            if c is not None:
                cwnd.append(c)
            if row.get("event") in events:
                events[row["event"]] += 1
    return {"cwnd_mean": mean(cwnd), "cwnd_max": max(cwnd) if cwnd else None,
            "cc_timeout_events": events["timeout"], "cc_fast_retx_events": events["fast_retx"]}


# ------------------------------------------------------------------ TCP (ss / snmp)

_RE = {k: re.compile(p) for k, p in {
    "cwnd": r"\bcwnd:(\d+)", "rtt": r"\brtt:([\d.]+)/([\d.]+)", "retrans": r"\bretrans:\d+/(\d+)",
    "bytes_sent": r"\bbytes_sent:(\d+)",
}.items()}

TCP_TRACE_FIELDS = ["timestamp_wall", "peer", "cwnd", "srtt_ms", "rttvar_ms", "retrans_total", "bytes_sent"]


def parse_ss_raw(raw_path, out_csv):
    """Surowy zrzut pętli `ss -tinH` (znaczniki 'T <ns>') -> tcp_trace.csv; zwraca podsumowanie."""
    raw_path = Path(raw_path)
    if not raw_path.exists():
        return {}
    rows, ts, peer = [], None, None
    for line in raw_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("T "):
            ts = int(line[2:].strip()) / 1e9
        elif line and not line[0].isspace():
            peer = line.split()[-1]
        elif line.strip() and peer and ts is not None:
            r = {"timestamp_wall": f"{ts:.6f}", "peer": peer}
            m = _RE["cwnd"].search(line)
            r["cwnd"] = m.group(1) if m else ""
            m = _RE["rtt"].search(line)
            r["srtt_ms"], r["rttvar_ms"] = (m.group(1), m.group(2)) if m else ("", "")
            m = _RE["retrans"].search(line)
            r["retrans_total"] = m.group(1) if m else "0"
            m = _RE["bytes_sent"].search(line)
            r["bytes_sent"] = m.group(1) if m else ""
            rows.append(r)
            peer = None
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TCP_TRACE_FIELDS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    cw = [float(r["cwnd"]) for r in rows if r["cwnd"]]
    rt = [float(r["srtt_ms"]) for r in rows if r["srtt_ms"]]
    return {"tcp_cwnd_mean": mean(cw), "tcp_cwnd_max": max(cw) if cw else None,
            "tcp_srtt_mean_ms": mean(rt), "tcp_trace_samples": len(rows)}


def tcp_retrans_segs(snmp_text):
    """Wartość TcpRetransSegs z /proc/net/snmp (dwie linie 'Tcp:' - nagłówek i wartości)."""
    lines = [ln.split() for ln in snmp_text.splitlines() if ln.startswith("Tcp:")]
    if len(lines) < 2:
        return None
    hdr, val = lines[0], lines[1]
    try:
        return int(val[hdr.index("RetransSegs")])
    except (ValueError, IndexError):
        return None


def run_summary(run_dir, events):
    out = client_snapshot_summary(events)
    out.update(server_rudp_summary(run_dir))
    out.update(cwnd_summary(run_dir))
    out.update(parse_ss_raw(Path(run_dir) / "tcp_ss_raw.txt", Path(run_dir) / "tcp_trace.csv"))
    return out


if __name__ == "__main__":
    rd = Path(sys.argv[1])
    evs = []
    for p in sorted(rd.glob("*_events.csv")) + sorted(rd.glob("client_*.csv")):
        with open(p, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter=";"):
                row["_client"] = p.stem
                evs.append(row)
    for k, v in run_summary(rd, evs).items():
        print(f"{k:28s} {v}")
