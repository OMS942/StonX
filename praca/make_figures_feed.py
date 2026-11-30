#!/usr/bin/env python3
"""Wykresy serii F (naprawa strat w strumieniu cen) z results_feed/ (runner_feed.py).

    python praca/make_figures_feed.py [--results results_feed] [--out praca/rys]

f1_feed_loss.png  - strata rezydualna i P99 wieku ticka w funkcji strat (F1, RTT 20 ms),
f2_feed_cost.png  - narzut bajtów na tick przy 2% strat (F1) i wiek naprawionych ticków w funkcji RTT (F2).
Wartości = średnia z powtórzeń; słupki błędu / pasy = min-max. Tabela z liczbami: f_feed_table.csv.
Kolumny feed_* przeliczamy z surowych *_events.csv bieżącą wersją feed_metrics.py (metrics.csv zostaje bez zmian).
"""
import argparse
import glob
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from make_figures import INK, MUTED, style  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import feed_metrics  # noqa: E402

ORDER = ["brak", "NACK", "R3", "X4"]
COLOR = {"brak": "#8a8a8a", "NACK": "#2a78d6", "R3": "#eb6834", "X4": "#1baf7a"}
MARKER = {"brak": "o", "NACK": "s", "R3": "^", "X4": "D"}
LABEL = {"brak": "bez naprawy", "NACK": "NACK", "R3": "powtórzenie R=3 + NACK", "X4": "XOR K=4 + NACK"}


def load(results):
    rows = []
    for p in glob.glob(f"{results}/*/*/run_*/metrics.csv"):
        df = pd.read_csv(p, sep=";")
        rd = Path(p).parent
        for k, v in feed_metrics.run_summary(rd, feed_metrics.load_events(rd)).items():
            df[k] = v
        df["series"] = Path(p).parts[-4]
        rows.append(df)
    d = pd.concat(rows, ignore_index=True)
    fec = d["feed_fec"].fillna("none").astype(str)
    d["fv"] = "NACK"
    d.loc[d["feed_nack"] == 0, "fv"] = "brak"
    d.loc[fec.str.startswith("rep"), "fv"] = "R3"
    d.loc[fec.str.startswith("xor"), "fv"] = "X4"
    d = d.copy()
    ticks = d["feed_ticks_sent"].clip(lower=1)
    # narzut na tick: FEC (raz na multicast) + odpowiedzi NACK (osobno dla każdego klienta, po TCP)
    d["fec_b_per_tick"] = d["feed_fec_bytes"].fillna(0) / ticks
    d["nack_b_per_tick"] = d["feed_nack_resp_bytes"].fillna(0) / ticks
    return d


def mm(g, col):
    return g[col].mean(), g[col].min(), g[col].max()


def line(ax, d, x, col, v, scale=1.0):
    g = d[d.fv == v].groupby(x)[col].agg(["mean", "min", "max"]).sort_index() * scale
    ax.plot(g.index, g["mean"], marker=MARKER[v], color=COLOR[v], label=LABEL[v], lw=1.6, ms=5)
    ax.fill_between(g.index, g["min"], g["max"], color=COLOR[v], alpha=0.15, lw=0)


def fig_loss(d, out):
    f1 = d[d.series == "F1"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.2, 2.9))
    for v in ORDER:
        line(a1, f1, "loss_percent", "feed_unrepaired_pct", v)
        line(a2, f1, "loss_percent", "feed_age_p99_ms", v)
    g = f1.groupby("loss_percent")["feed_raw_loss_pct"].mean()
    a1.plot(g.index, g.values, ls="--", color=MUTED, lw=0.9, label="strata przed naprawą")
    a1.set_xlabel("straty na łączu [%]")
    a1.set_ylabel("ticki niedostarczone [%]")
    a1.set_title("Strata widoczna dla aplikacji", fontsize=9, color=INK, loc="left")
    a1.legend(fontsize=6.5, loc="upper left")
    a2.set_xlabel("straty na łączu [%]")
    a2.set_yscale("log")
    a2.set_ylabel("wiek ticka, P99 [ms] (skala log.)")
    a2.set_title("Opóźnienie wydania ticka (P99)", fontsize=9, color=INK, loc="left")
    fig.tight_layout()
    fig.savefig(out / "f1_feed_loss.png")
    plt.close(fig)


def fig_cost(d, out):
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.2, 2.9))
    f1 = d[(d.series == "F1") & (d.loss_percent == 2)]
    xs = range(len(ORDER))
    fec = [f1[f1.fv == v]["fec_b_per_tick"].mean() for v in ORDER]
    nack = [f1[f1.fv == v]["nack_b_per_tick"].mean() for v in ORDER]
    a1.bar(xs, [30] * len(ORDER), color="#d9d9d9", label="dane (30 B)", linewidth=0)
    a1.bar(xs, fec, bottom=[30] * len(ORDER), color=[COLOR[v] for v in ORDER], label="FEC", linewidth=0)
    a1.bar(xs, nack, bottom=[30 + f for f in fec], color=[COLOR[v] for v in ORDER], alpha=0.45,
           hatch="///", label="odpowiedzi NACK", linewidth=0)
    for x, f, n in zip(xs, fec, nack):
        a1.text(x, 30 + f + n + 2, f"{30 + f + n:.0f}", ha="center", fontsize=7, color=INK)
    a1.set_xticks(list(xs), ["bez\nnaprawy", "NACK", "R=3", "XOR\nK=4"])
    a1.set_ylim(0, max(30 + f + n for f, n in zip(fec, nack)) * 1.18)
    a1.set_ylabel("bajty na tick (nadawane przez serwer)")
    a1.set_title("Koszt na tick przy 2% strat", fontsize=9, color=INK, loc="left")
    a1.legend(fontsize=6.5, loc="upper left")

    f2 = d[(d.loss_percent == 2) & (d.series.isin(["F1", "F2"]))].copy()
    f2["rtt_ms"] = 2 * f2["delay_ms"]
    for v in ["NACK", "R3", "X4"]:
        sub = f2[f2.fv == v].copy()
        # wiek ticków naprawionych: przez NACK albo z FEC (ważony liczbą ticków naprawionych każdą drogą)
        n_f, n_n = sub["feed_repaired_fec"].fillna(0), sub["feed_repaired_nack"].fillna(0)
        sub["rep_age"] = ((sub["feed_age_fec_mean_ms"].fillna(0) * n_f + sub["feed_age_nack_mean_ms"].fillna(0) * n_n)
                          / (n_f + n_n).clip(lower=1))
        line(a2, sub, "rtt_ms", "rep_age", v)
    a2.set_xlabel("RTT ścieżki [ms]")
    a2.set_ylabel("wiek naprawionego ticka [ms]")
    a2.set_title("Czas naprawy luki (2% strat)", fontsize=9, color=INK, loc="left")
    a2.legend(fontsize=6.5, loc="upper left")
    fig.tight_layout()
    fig.savefig(out / "f2_feed_cost.png")
    plt.close(fig)


def table(d, out):
    cols = ["feed_raw_loss_pct", "feed_unrepaired_pct", "feed_fec_recovered", "feed_nack_requests",
            "feed_age_p50_ms", "feed_age_p99_ms", "feed_fec_overhead_pct", "fec_b_per_tick", "nack_b_per_tick",
            "order_rtt_p50_ms"]
    cols = [c for c in cols if c in d.columns]
    t = d.groupby(["series", "delay_ms", "loss_percent", "fv"])[cols].mean().round(2)
    t["runs"] = d.groupby(["series", "delay_ms", "loss_percent", "fv"]).size()
    t.to_csv(out / "f_feed_table.csv", sep=";")
    print(t.to_string())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_feed")
    ap.add_argument("--out", default="praca/rys")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    style()
    d = load(a.results)
    fig_loss(d, out)
    fig_cost(d, out)
    table(d, out)


if __name__ == "__main__":
    main()
