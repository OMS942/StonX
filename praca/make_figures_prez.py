#!/usr/bin/env python3
"""Uproszczone wykresy do prezentacji: opisowe nazwy wariantów zamiast liter A/B/C2, większe czcionki.

    python praca/make_figures_prez.py --results ../results_rudp --override ../results_rudp_v2

p_queue.png - mediana RTT zleceń przy kolejce 1000 pakietów (E2, 5 klientów),
p_loss.png  - mediana czasu pobrania snapshotu 200 KB w funkcji strat przy RTT 100 ms (E1).
"""
import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import make_figures as mf  # noqa: E402

NAME = {"A": "TCP (wspólne połączenie)", "A2": "TCP (osobne połączenie)", "B": "RUDP, stałe okno",
        "C": "RUDP, AIMD stratowe", "C2": "RUDP, AIMD opóźnieniowe"}


def p_queue(d, out):
    e = d[(d.series == "E2") & (d.num_clients == 5) & (d.queue_pkts == 1000)]
    vs = [v for v in ["A", "A2", "B", "C", "C2"] if v in set(e.variant)]
    g = e.groupby("variant").order_rtt_p50_ms.mean().reindex(vs)
    fig, ax = plt.subplots(figsize=(6.0, 3.6))
    ys = range(len(vs))[::-1]
    bars = ax.barh(list(ys), g.values, color=[mf.COLOR[v] for v in vs], height=0.62, edgecolor="white", linewidth=2)
    for b, val in zip(bars, g.values):
        ax.text(b.get_width() + 6, b.get_y() + b.get_height() / 2, f"{val:.0f} ms", va="center",
                fontsize=11, color=mf.INK)
    ax.set_yticks(list(ys), [NAME[v] for v in vs], fontsize=11)
    ax.set_xlabel("mediana RTT zleceń [ms]", fontsize=11)
    ax.set_xlim(0, g.max() * 1.22)
    ax.grid(axis="y", visible=False)
    ax.set_title("Opóźnienie zleceń podczas pobierania snapshotów\n(kolejka 1000 pakietów, RTT ścieżki 20 ms)",
                 fontsize=11, color=mf.INK, loc="left")
    fig.tight_layout()
    fig.savefig(out / "p_queue.png", dpi=200)
    plt.close(fig)


def p_loss(d, out):
    e = d[(d.series == "E1") & (d.delay_ms == 50)]
    fig, ax = plt.subplots(figsize=(6.0, 3.6))
    for v in ["A", "B", "C", "C2"]:
        g = e[e.variant == v].groupby("loss_percent").snap_rtt_p50_ms.mean() / 1000
        ax.plot(g.index, g.values, color=mf.COLOR[v], marker=mf.MARKER[v], ms=6, lw=2, label=NAME[v])
    ax.set_yscale("log")
    ax.set_yticks([0.5, 1, 2, 5, 10, 20], ["0,5", "1", "2", "5", "10", "20"])
    ax.set_xlabel("straty pakietów [%]", fontsize=11)
    ax.set_ylabel("czas pobrania [s]", fontsize=11)
    ax.set_title("Pobranie snapshotu 200 KB przy losowych stratach\n(RTT 100 ms, skala logarytmiczna)",
                 fontsize=11, color=mf.INK, loc="left")
    ax.legend(fontsize=9.5, loc="lower right")
    fig.tight_layout()
    fig.savefig(out / "p_loss.png", dpi=200)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--override", default="")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "rys"))
    a = ap.parse_args()
    out = Path(a.out)
    mf.style()
    plt.rcParams.update({"xtick.labelsize": 10, "ytick.labelsize": 10})
    d = mf.load(a.results, a.override or None)
    p_queue(d, out)
    p_loss(d, out)
    print("zapisano p_queue.png, p_loss.png w", out)


if __name__ == "__main__":
    main()
