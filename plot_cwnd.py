#!/usr/bin/env python3
"""Wykres jednego przebiegu: okno RUDP i TCP w czasie + RTT zleceń na wspólnej osi.

    python plot_cwnd.py results_rudp/E2/<exp>/run_1 [--out cwnd.png] [--from 10 --to 20]

Źródła (wspólny czas ścienny): cwnd_trace.csv (RUDP, serwer), tcp_trace.csv (ss na serwerze),
h*_events.csv (RTT zleceń u klientów). Pokazuje, czy sterowanie snapshotem podbija kolejkę.
"""
import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402


def read(path):
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--from", dest="t_from", type=float, default=None, help="s od startu")
    ap.add_argument("--to", dest="t_to", type=float, default=None, help="s od startu")
    args = ap.parse_args()
    rd = args.run_dir

    rudp = [(float(r["timestamp_wall"]), float(r["cwnd"]), r["peer"]) for r in read(rd / "cwnd_trace.csv")]
    tcp = [(float(r["timestamp_wall"]), float(r["cwnd"]), r["peer"]) for r in read(rd / "tcp_trace.csv")
           if r.get("cwnd")]
    orders = []
    for p in sorted(rd.glob("h*_events.csv")):
        for r in read(p):
            if r["event"] == "receive" and r["message_type"] == "order_resp" and r["rtt_ms"]:
                orders.append((float(r["timestamp_wall"]), float(r["rtt_ms"])))

    all_t = [t for t, *_ in rudp + tcp + orders]
    if not all_t:
        raise SystemExit(f"brak danych w {rd}")
    t0 = min(all_t)

    def keep(t):
        x = t - t0
        return (args.t_from is None or x >= args.t_from) and (args.t_to is None or x <= args.t_to)

    fig, (ax1, ax2) = plt.subplots(2, 1, sharex=True, figsize=(11, 6.5))
    for label, data, unit in (("RUDP", rudp, "chunki"), ("TCP", tcp, "MSS")):
        peers = sorted({p for *_, p in data})
        for peer in peers:
            pts = [(t - t0, c) for t, c, p in data if p == peer and keep(t)]
            if pts:
                xs, ys = zip(*pts)
                ax1.step(xs, ys, where="post", lw=0.9, label=f"{label} {peer} [{unit}]")
    ax1.set_ylabel("cwnd")
    ax1.legend(fontsize=7, ncol=3, loc="upper right")
    ax1.grid(alpha=0.3)

    pts = [(t - t0, r) for t, r in orders if keep(t)]
    if pts:
        xs, ys = zip(*pts)
        ax2.plot(xs, ys, ".", ms=2.5, color="tab:red")
    ax2.set_ylabel("RTT zlecenia [ms]")
    ax2.set_xlabel("czas od startu [s]")
    ax2.grid(alpha=0.3)

    fig.suptitle(rd.as_posix(), fontsize=9)
    fig.tight_layout()
    out = args.out or rd / "cwnd_rtt.png"
    fig.savefig(out, dpi=150)
    print(out)


if __name__ == "__main__":
    main()
