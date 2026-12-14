#!/usr/bin/env python3
"""Wykresy do pracy: system bazowy (results/) i serie RUDP E0-E7 (runner_rudp.py).

    python praca/make_figures.py [--results ../results_rudp] [--override ../results_rudp_v2]
                                 [--baseline ../results] [--out praca/rys]

--override: katalog powtórki (np. C2/D po poprawce 7e6431f); jego konfiguracje zastępują
te same konfiguracje z --results (klucz = seria + nazwa katalogu bez znacznika czasu).
"""
import argparse
import glob
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

# Paleta kategoryczna (stała kolejność, sprawdzona walidatorem CVD), znaczniki jako drugie kodowanie
VARIANTS = ["A", "A2", "B", "C", "C2", "D"]
COLOR = dict(zip(VARIANTS, ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300"]))
MARKER = dict(zip(VARIANTS, ["o", "s", "^", "D", "v", "P"]))
LABEL = {"A": "A: TCP", "A2": "A2: TCP osobne", "B": "B: RUDP fixed:16", "C": "C: RUDP AIMD",
         "C2": "C2: RUDP AIMD opóźn.", "D": "D: C2 + FEC"}
SERIES_COLORS = list(COLOR.values())
INK, MUTED, GRID, NEUTRAL = "#1f1f1e", "#6b6b68", "#e6e6e3", "#a3a3a0"
PRELIM = set()   # warianty z wynikami wstępnymi (bez --override po poprawce: {"C2", "D"})


def style():
    plt.rcParams.update({
        "font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED,
        "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True,
        "legend.frameon": False, "figure.dpi": 150, "savefig.bbox": "tight",
    })


def _cfg_key(run_dir):
    return re.sub(r"_\d{8}_\d{6}$", "", Path(run_dir).parent.name)


def _load(results):
    rows = []
    for p in glob.glob(f"{results}/E*/*/run_*/metrics.csv"):
        df = pd.read_csv(p, sep=";")
        df["series"] = Path(p).parts[-4]
        df["run_dir"] = str(Path(p).parent)
        df["key"] = df["series"] + "/" + _cfg_key(df["run_dir"].iloc[0])
        rows.append(df)
    return pd.concat(rows, ignore_index=True)


def load(results, override=None):
    d = _load(results)
    if override:
        o = _load(override)
        d = pd.concat([d[~d.key.isin(set(o.key))], o], ignore_index=True)
    return d


def bar_labels(ax, bars, fmt="{:.0f}"):
    for b in bars:
        h = b.get_height()
        ax.annotate(fmt.format(h), (b.get_x() + b.get_width() / 2, h), xytext=(0, 2),
                    textcoords="offset points", ha="center", va="bottom", fontsize=7, color=INK)


def prelim_note(fig, variants):
    if PRELIM & set(variants):
        fig.text(0.01, -0.02, "C2/D: wyniki wstępne (przed poprawką pomiaru RTT, do powtórzenia)",
                 fontsize=7, color=MUTED)


def ls_for(v):
    return "--" if v in PRELIM else "-"


# ================================================================ system bazowy (results/)

def load_baseline(results):
    rows = []
    for p in glob.glob(f"{results}/exp_*/run_*/metrics.csv"):
        rows.append(pd.read_csv(p, sep=";"))
    b = pd.concat(rows, ignore_index=True)
    b = b[b.interrupted == 0].copy()
    dur = b.test_duration_s.clip(lower=1)
    b["offered"] = b.num_clients / b.order_freq_s            # zleceń/s wysyłanych przez wszystkich
    b["timeouts_s"] = b.timeouts / dur
    # odsetek utraconych ticków feedu (licznik luk seq / (odebrane + luki))
    b["feed_loss_pct"] = 100 * b.feed_lost_messages / (b.price_update_count + b.feed_lost_messages)
    return b


def fig_b_delay(b, out):
    s = b[(b.num_clients == 5) & (b.order_freq_s == 0.5) & (b.snap_freq_s == 10) & (b.bw_mbps == 100)
          & (b.loss_percent == 0)]
    g = s.groupby("delay_ms").agg(m=("order_resp_rtt_mean_ms", "mean"), p99=("order_resp_rtt_p99_ms", "mean"),
                                  n=("run_id", "size"))
    fig, ax = plt.subplots(figsize=(5.4, 3.1))
    xs = range(0, 201, 10)
    ax.plot(xs, [2 * x for x in xs], color=MUTED, lw=1, ls=":", label="teoria: RTT = 2 × opóźnienie")
    ax.plot(g.index, g.m, color=SERIES_COLORS[0], marker="o", ms=5, lw=1.6, label="średnia")
    ax.plot(g.index, g.p99, color=SERIES_COLORS[1], marker="s", ms=5, lw=1.6, label="P99")
    ax.set_xlabel("opóźnienie jednokierunkowe łącza [ms]")
    ax.set_ylabel("RTT zlecenia [ms]")
    ax.legend(fontsize=7)
    ax.set_title("System bazowy: RTT zleceń a opóźnienie (5 klientów, 100 Mb/s, 0% strat)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "b1_rtt_vs_delay.png")
    plt.close(fig)


def fig_b_loss(b, out):
    s = b[(b.num_clients == 5) & (b.order_freq_s == 0.5) & (b.snap_freq_s == 10) & (b.bw_mbps == 100)]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.2))
    for i, delay in enumerate([0, 25, 50, 100]):
        g = s[s.delay_ms == delay].groupby("loss_percent").agg(p99=("order_resp_rtt_p99_ms", "mean"),
                                                                fl=("feed_loss_pct", "mean"))
        if len(g) < 2:
            continue
        kw = dict(color=SERIES_COLORS[i], marker=list(MARKER.values())[i], ms=5, lw=1.6,
                  label=f"RTT bazowe {2 * delay:.0f} ms")
        axes[0].plot(g.index, g.p99, **kw)
        axes[1].plot(g.index, g.fl, **kw)
    axes[0].axhline(200, color=MUTED, lw=0.8, ls=":")
    axes[0].text(6, 140, "RTO_min = 200 ms", fontsize=7, color=MUTED)
    axes[0].set_yscale("log")
    axes[0].set_xlabel("straty pakietów [%]")
    axes[0].set_ylabel("RTT zleceń P99 [ms]")
    axes[0].set_title("zlecenia (TCP)", fontsize=9, color=INK)
    # loss ustawiane na obu łączach (host-s1, s1-serwer) -> strata na ścieżce 1-(1-p)^2
    ps = [x / 10 for x in range(0, 101)]
    axes[1].plot(ps, [100 * (1 - (1 - p / 100) ** 2) for p in ps], color=MUTED, lw=1, ls=":",
                 label="teoria: 1−(1−p)² (2 łącza)")
    axes[1].set_xlabel("straty pakietów [%]")
    axes[1].set_ylabel("utracone ticki feedu [%]")
    axes[1].set_title("feed (UDP multicast, bez retransmisji)", fontsize=9, color=INK)
    axes[1].legend(fontsize=7)
    fig.suptitle("System bazowy: wpływ losowych strat (5 klientów, 100 Mb/s)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "b2_loss.png")
    plt.close(fig)


def fig_b_bw(b, out):
    s = b[(b.snap_freq_s == 10) & (b.delay_ms == 10) & (b.loss_percent == 0)]
    fig, ax = plt.subplots(figsize=(5.4, 3.1))
    for i, (c, of) in enumerate([(5, 0.5), (20, 5)]):
        g = s[(s.num_clients == c) & (s.order_freq_s == of)].groupby("bw_mbps").snapshot_resp_rtt_mean_ms.mean()
        if len(g) < 2:
            continue
        ax.plot(g.index, g.values, color=SERIES_COLORS[i], marker=list(MARKER.values())[i], ms=5, lw=1.6,
                label=f"{c} klientów")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xticks([1, 5, 10, 25, 50, 100], ["1", "5", "10", "25", "50", "100"])
    ax.set_xlabel("przepustowość łącza [Mb/s]")
    ax.set_ylabel("czas odpowiedzi na snapshot, średnio [ms]")
    ax.legend(fontsize=7)
    ax.set_title("System bazowy: czas snapshotu a przepustowość (RTT 20 ms)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "b3_snapshot_vs_bw.png")
    plt.close(fig)


def fig_b_scale(b, out):
    s = b[(b.snap_freq_s == 10) & (b.bw_mbps == 100) & (b.delay_ms == 0) & (b.loss_percent == 0)]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.2))
    for i, c in enumerate([5, 20, 50, 100]):
        g = s[s.num_clients == c].groupby("offered").agg(rtt=("order_resp_rtt_mean_ms", "mean"),
                                                         cpu=("server_cpu_avg_percent", "mean"))
        kw = dict(color=SERIES_COLORS[i], marker=list(MARKER.values())[i], ms=5, lw=1.6, label=f"{c} klientów")
        axes[0].plot(g.index, g.rtt, **kw)
        axes[1].plot(g.index, g.cpu, **kw)
    for ax in axes:
        ax.set_xscale("log")
        ax.set_xlabel("oferowane obciążenie [zleceń/s, łącznie]")
        ax.axvspan(5000, 10000, color=GRID, alpha=0.8, lw=0)
    axes[0].set_yscale("log")
    axes[0].set_ylabel("RTT zleceń, średnio [ms]")
    axes[1].set_ylabel("CPU procesu serwera, średnio [%]")
    axes[1].axhline(100, color=MUTED, lw=0.8, ls=":")
    axes[0].legend(fontsize=7)
    fig.suptitle("System bazowy: nasycenie serwera (100 Mb/s, opóźnienie 0); pas = 5-10 tys. zleceń/s",
                 fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "b4_saturation.png")
    plt.close(fig)


# ================================================================ E2

def fig_e2_bars(d, out):
    e = d[(d.series == "E2") & (d.num_clients == 5)]
    vs = [v for v in ["A", "A2", "B", "C", "C2"] if v in set(e.variant)]
    fig, axes = plt.subplots(2, 2, figsize=(7.2, 5.0), sharey="row")
    for col, q in enumerate([40, 1000]):
        for row, (m, title) in enumerate([("order_rtt_p50_ms", "mediana"), ("order_rtt_p99_ms", "P99")]):
            ax = axes[row][col]
            g = e[e.queue_pkts == q].groupby("variant")[m].mean().reindex(vs)
            bars = ax.bar(range(len(vs)), g.values, color=[COLOR[v] for v in vs], width=0.7,
                          edgecolor="white", linewidth=2)
            for b, v in zip(bars, vs):
                if v in PRELIM:
                    b.set_hatch("///")
            bar_labels(ax, bars)
            ax.set_xticks(range(len(vs)), vs)
            ax.set_title(f"RTT zleceń ({title}), kolejka {q} pakietów", fontsize=9, color=INK)
            if col == 0:
                ax.set_ylabel("ms")
    fig.suptitle("E2: wpływ transmisji snapshotów na opóźnienie zleceń (5 klientów, 10 Mb/s, RTT 20 ms)",
                 fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, vs)
    fig.savefig(out / "e2_order_rtt.png")
    plt.close(fig)


def fig_e2_timeline(d, out):
    e = d[(d.series == "E2") & (d.num_clients == 5) & (d.queue_pkts == 1000)]
    picks = [(v, e[e.variant == v].run_dir.iloc[0]) for v in ["A", "C2"] if v in set(e.variant)]
    fig, axes = plt.subplots(len(picks), 1, figsize=(7.2, 4.6), sharex=True, sharey=True)
    for ax, (v, rd) in zip(axes, picks):
        pts = []
        for p in glob.glob(rd + "/h*_events.csv"):
            ev = pd.read_csv(p, sep=";")
            o = ev[(ev.event == "receive") & (ev.message_type == "order_resp")]
            pts.append(o[["timestamp_wall", "rtt_ms"]])
        o = pd.concat(pts)
        t0 = o.timestamp_wall.min()
        ax.plot(o.timestamp_wall - t0, o.rtt_ms, ms=2, color=COLOR[v], marker=MARKER[v], linestyle="none")
        ax.set_yscale("log")
        ax.set_yticks([20, 50, 100, 200, 500, 1000], ["20", "50", "100", "200", "500", "1000"])
        ax.set_ylabel("RTT zlecenia [ms]")
        ax.set_title(LABEL[v], fontsize=9, loc="left", color=INK)
    axes[-1].set_xlabel("czas od startu [s]")
    fig.suptitle("E2: RTT pojedynczych zleceń w czasie (5 klientów, kolejka 1000)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "e2_timeline.png")
    plt.close(fig)


# ================================================================ E1

def fig_e1(d, out):
    e = d[d.series == "E1"]
    vs = [v for v in ["A", "B", "C", "C2", "D"] if v in set(e.variant)]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.3), sharey=True)
    for ax, delay in zip(axes, [10, 50]):
        sub = e[e.delay_ms == delay]
        for v in vs:
            g = sub[sub.variant == v].groupby("loss_percent").snap_rtt_p50_ms.mean() / 1000
            ax.plot(g.index, g.values, color=COLOR[v], marker=MARKER[v], ms=5, lw=1.6,
                    ls=ls_for(v), label=LABEL[v])
        ax.set_yscale("log")
        ax.set_xlabel("straty pakietów [%]")
        ax.set_title(f"RTT {2 * delay} ms", fontsize=9, color=INK)
    axes[0].set_ylabel("czas pobrania snapshotu, mediana [s]")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, fontsize=7, loc="lower center", ncol=5, bbox_to_anchor=(0.5, -0.06))
    fig.suptitle("E1: czas pobrania snapshotu 200 KB a straty (3 klientów, 10 Mb/s)", fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, vs)
    fig.savefig(out / "e1_snapshot_vs_loss.png")
    plt.close(fig)


def fig_overhead(d, out):
    """Struktura narzutu RUDP: nagłówki, ACK, retransmisje, parity (E1, RTT 20 ms)."""
    e = d[(d.series == "E1") & (d.delay_ms == 10)]
    vs = [v for v in ["B", "C", "C2", "D"] if v in set(e.variant)]
    parts = [("overhead_hdr", "nagłówki", NEUTRAL), ("overhead_ack", "ACK", SERIES_COLORS[0]),
             ("overhead_retx", "retransmisje", SERIES_COLORS[1]), ("overhead_fec", "parity FEC", COLOR["D"])]
    losses = [0, 2, 5]
    fig, axes = plt.subplots(1, len(losses), figsize=(7.2, 3.1), sharey=True)
    for ax, loss in zip(axes, losses):
        g = e[e.loss_percent == loss].groupby("variant")[[p[0] for p in parts]].mean().reindex(vs).clip(lower=0)
        bottom = pd.Series(0.0, index=vs)
        for col, lab, c in parts:
            ax.bar(vs, g[col] * 100, bottom=bottom * 100, color=c, edgecolor="white", linewidth=2, label=lab)
            bottom += g[col]
        for i, v in enumerate(vs):
            ax.annotate(f"{bottom[v] * 100:.0f}%", (i, bottom[v] * 100), xytext=(0, 2),
                        textcoords="offset points", ha="center", fontsize=7, color=INK)
        ax.set_title(f"straty {loss}%", fontsize=9, color=INK)
    axes[0].set_ylabel("bajty narzutu [% danych użytecznych]")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, fontsize=7, loc="lower center", ncol=4, bbox_to_anchor=(0.5, -0.06))
    fig.suptitle("Koszt RUDP: struktura narzutu (E1, 3 klientów, 10 Mb/s, RTT 20 ms)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "e1_overhead.png")
    plt.close(fig)


# ================================================================ E3

def fig_e3(d, out):
    e = d[(d.series == "E3") & (d.loss_percent == 0)]
    payload_bits = 1_000_044 * 8
    e = e.assign(gp=payload_bits / (e.snap_transfer_ms_mean * 1000))
    b = e[e.variant == "B"].copy()
    b["w"] = b.cc.str.split(":").str[1].astype(int)
    g = b.groupby("w").agg(gp=("gp", "mean"), retx=("rudp_retx", "mean"))
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.2))
    ws = list(range(1, 270))
    rtt, link = 0.1, 10.0
    axes[0].plot(ws, [min(w * 1187 * 8 / rtt / 1e6, link) for w in ws], color=MUTED, lw=1, ls=":",
                 label="teoria: min(W·chunk/RTT, C)")
    axes[0].plot(g.index, g.gp, color=COLOR["B"], marker=MARKER["B"], ms=6, lw=1.6, label="B: okno stałe")
    for w, row in g.iterrows():
        axes[0].annotate(f"{row.gp:.1f}", (w, row.gp), xytext=(4, -10), textcoords="offset points", fontsize=7)
    for v in ["C", "C2"]:     # sterowanie adaptacyjne: punkt przy średnim oknie
        s = e[e.variant == v]
        if len(s):
            axes[0].plot(s.cwnd_mean.mean(), s.gp.mean(), color=COLOR[v], marker=MARKER[v], ms=7,
                         ls="none", label=f"{LABEL[v]} (średnie okno)")
    axes[0].axvline(105, color=MUTED, lw=0.8)
    axes[0].text(110, 2.0, "BDP ≈ 105\nchunków", fontsize=7, color=MUTED)
    axes[0].set_xlabel("okno W [chunki]")
    axes[0].set_ylabel("przepływność transferu [Mb/s]")
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, fontsize=7, loc="lower center", ncol=2, bbox_to_anchor=(0.5, -0.11))
    bars = axes[1].bar([str(w) for w in g.index], g.retx, color=COLOR["B"], edgecolor="white", linewidth=2)
    bar_labels(axes[1], bars)
    axes[1].set_xlabel("okno W [chunki]")
    axes[1].set_ylabel("retransmisje / 60 s")
    axes[1].set_title("koszt okna > BDP + kolejka", fontsize=9, color=INK)
    fig.suptitle("E3: okno a iloczyn pasmo × opóźnienie (1 MB, 10 Mb/s, RTT 100 ms, 0% strat)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "e3_window_bdp.png")
    plt.close(fig)


# ================================================================ E4

def fig_e4(d, out):
    e = d[(d.series == "E4")]
    e = e.assign(k=e.fec_k.fillna(0).astype(int))
    losses = [1, 5]
    fig, axes = plt.subplots(1, 3, figsize=(7.4, 3.1))
    x_of = lambda ks: [str(k) if k else "bez" for k in ks]   # noqa: E731
    g5 = e[e.loss_percent == 5].groupby("k").agg(fec=("overhead_fec", "mean"), retx=("overhead_retx", "mean"))
    x = x_of(g5.index)
    axes[0].bar(x, g5.fec * 100, color=COLOR["D"], edgecolor="white", linewidth=2, label="parzystość")
    axes[0].bar(x, g5.retx * 100, bottom=g5.fec * 100, color=SERIES_COLORS[1], edgecolor="white",
                linewidth=2, label="retransmisje")
    axes[0].set_ylabel("narzut [% danych użytecznych]")
    axes[0].set_xlabel("K (5% strat)")
    axes[0].set_ylim(0, 52)     # miejsce na legendę nad słupkami
    axes[0].legend(fontsize=7, loc="upper right")
    for ax, loss in zip(axes[1:], losses):
        g = e[e.loss_percent == loss].groupby("k").snap_rtt_p50_ms.mean() / 1000
        cols = [COLOR["C2"] if k == 0 else COLOR["D"] for k in g.index]
        bars = ax.bar(x_of(g.index), g.values, color=cols, edgecolor="white", linewidth=2)
        bar_labels(ax, bars, "{:.2f}")
        ax.margins(y=0.12)
        ax.set_xlabel(f"K ({loss}% strat)")
        ax.set_title(f"czas pobrania, mediana [s]", fontsize=9, color=INK)
    fig.suptitle("E4: FEC XOR (D) vs C2 bez FEC (3 klientów, RTT 100 ms), narzut a czas pobrania",
                 fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, ["D"])
    fig.savefig(out / "e4_fec.png")
    plt.close(fig)


def fig_e4_theory(d, out):
    """Skuteczność XOR: odsetek utraconych chunków odtworzonych z parity vs teoria.

    Utracone chunki danych = odtworzone FEC + retransmisje - duplikaty u klienta (retransmisje po utracie
    ACK, gdy klient chunk już miał). Strata jest ustawiana na obu łączach ścieżki, więc
    p_ścieżki = 1-(1-p)^2, a chunk da się odtworzyć, gdy pozostałe K-1 chunków bloku i parity dotarły:
    P = (1-p_ścieżki)^K.
    """
    e = d[(d.series == "E4") & (d.variant == "D")].copy()
    lost = e.fec_recovered + e.rudp_retx - e.snap_dups
    e["eff"] = e.fec_recovered / lost.where(lost > 0)
    g = e.groupby(["fec_k", "loss_percent"]).eff.mean()
    fig, ax = plt.subplots(figsize=(5.4, 3.1))
    ps = [x / 100 for x in range(0, 1101)]
    for i, k in enumerate(sorted(e.fec_k.dropna().unique())):
        k = int(k)
        ax.plot(ps, [(1 - p / 100) ** (2 * k) * 100 for p in ps], color=SERIES_COLORS[i], lw=1, ls=":")
        gk = g.loc[k]
        ax.plot(gk.index, gk.values * 100, color=SERIES_COLORS[i], marker=list(MARKER.values())[i], ms=6,
                ls="none", label=f"K = {k}")
    ax.plot([], [], color=MUTED, lw=1, ls=":", label="teoria: (1-p_ścieżki)^K")
    ax.set_xlabel("straty ustawione na łączu [%] (na ścieżce ≈ 2×)")
    ax.set_ylabel("odtworzone z FEC [% utraconych]")
    ax.set_ylim(0, 100)
    ax.legend(fontsize=7)
    ax.set_title("E4: skuteczność FEC XOR, pomiar (punkty) a teoria (linie)", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "e4_fec_theory.png")
    plt.close(fig)


# ================================================================ E5

def fig_e5(d, out):
    e = d[d.series == "E5"]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.1))
    for v in ["A", "C2"]:
        g = e[e.variant == v].groupby("num_clients").agg(cpu=("server_cpu_avg_percent", "mean"),
                                                         snap=("snap_rtt_p50_ms", "mean"))
        kw = dict(color=COLOR[v], marker=MARKER[v], ms=5, lw=1.6, ls=ls_for(v), label=LABEL[v])
        axes[0].plot(g.index, g.cpu, **kw)
        axes[1].plot(g.index, g.snap, **kw)
    axes[0].set_ylabel("CPU procesu serwera, średnio [%]")
    axes[1].set_ylabel("czas pobrania snapshotu, mediana [ms]")
    axes[1].set_yscale("log")
    for ax in axes:
        ax.set_xlabel("liczba klientów")
    axes[0].legend(fontsize=7)
    fig.suptitle("E5: koszt obliczeniowy RUDP w Pythonie (100 Mb/s, snapshot 200 KB co 2 s)", fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, ["C2"])
    fig.savefig(out / "e5_cpu.png")
    plt.close(fig)


# ================================================================ E6

def fig_e6(d, out):
    rows = []
    for run in sorted(set(d[d.series == "E6"].run_dir)):
        mix = json.load(open(run + "/config.json", encoding="utf-8"))["snapshot"]["variant"]
        other = mix.split("+")[1]
        for p in glob.glob(run + "/h*_events.csv"):
            h = int(Path(p).name[1:].split("_")[0])
            ev = pd.read_csv(p, sep=";")
            s = ev[(ev.event == "receive") & (ev.message_type == "snapshot_resp")
                   & ev.detail.fillna("").str.contains("kind=full")]
            rows.append(dict(mix=mix, grp="A" if h % 2 else other, p50=s.rtt_ms.median()))
    g = pd.DataFrame(rows).groupby(["mix", "grp"]).p50.mean() / 1000
    fig, ax = plt.subplots(figsize=(5.2, 3.0))
    xs, cols, labels = [], [], []
    for i, mix in enumerate(["A+C", "A+C2"]):
        for j, grp in enumerate(["A", mix.split("+")[1]]):
            xs.append(i * 2.6 + j)
            cols.append(COLOR[grp])
            labels.append(LABEL[grp].split(":")[0])
    vals = [g[("A+C", "A")], g[("A+C", "C")], g[("A+C2", "A")], g[("A+C2", "C2")]]
    bars = ax.bar(xs, vals, color=cols, edgecolor="white", linewidth=2)
    bar_labels(ax, bars, "{:.2f}")
    ax.set_xticks(xs, labels)
    ax.set_ylabel("czas pobrania snapshotu, mediana [s]")
    ax.text(0.5, -0.2, "A + C", transform=ax.get_xaxis_transform(), ha="center", fontsize=8)
    ax.text(3.1, -0.2, "A + C2", transform=ax.get_xaxis_transform(), ha="center", fontsize=8)
    ax.set_title("E6: TCP i RUDP na wspólnym łączu (6 klientów, kolejka 1000)", fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, ["C2"])
    fig.savefig(out / "e6_coexistence.png")
    plt.close(fig)


# ================================================================ E7

def fig_e7(d, out):
    e = d[d.series == "E7"]
    vs = [v for v in ["A", "C2", "D"] if v in set(e.variant)]
    sizes = sorted(e.snap_limit.unique())
    names = {1000: "20 KB", 10000: "200 KB", 50000: "1 MB"}
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.2))
    w = 0.8 / len(vs)
    for j, v in enumerate(vs):
        g = e[e.variant == v].groupby("snap_limit").agg(snap=("snap_rtt_p50_ms", "mean"),
                                                        to=("snap_full_timeouts", "mean")).reindex(sizes)
        xs = [i + (j - (len(vs) - 1) / 2) * w for i in range(len(sizes))]
        axes[0].bar(xs, g.snap / 1000, width=w, color=COLOR[v], edgecolor="white", linewidth=1.5, label=LABEL[v])
        axes[1].bar(xs, g.to, width=w, color=COLOR[v], edgecolor="white", linewidth=1.5)
    for ax in axes:
        ax.set_xticks(range(len(sizes)), [names.get(s, str(s)) for s in sizes])
        ax.set_xlabel("rozmiar snapshotu")
    axes[0].set_yscale("log")
    axes[0].set_ylabel("czas pobrania, mediana [s]")
    axes[1].set_ylabel("snapshoty po timeoucie / 60 s")
    axes[0].legend(fontsize=7)
    fig.suptitle("E7: rozmiar snapshotu (5 klientów, 10 Mb/s, RTT 20 ms, 2% strat, snapshot co 2 s)",
                 fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "e7_size.png")
    plt.close(fig)


def main():
    global PRELIM
    root = Path(__file__).resolve().parents[1]
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(root / "results_rudp"))
    ap.add_argument("--override", default="", help="np. results_rudp_v2 (powtórka C2/D po poprawce)")
    ap.add_argument("--baseline", default="", help="katalog wyników systemu bazowego (np. results)")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "rys"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    style()
    if not args.override:
        PRELIM = {"C2", "D"}
    d = load(args.results, args.override or None)
    for f in (fig_e2_bars, fig_e2_timeline, fig_e1, fig_overhead, fig_e3, fig_e4, fig_e4_theory,
              fig_e5, fig_e6, fig_e7):
        f(d, out)
    if args.baseline:
        b = load_baseline(args.baseline)
        for f in (fig_b_delay, fig_b_loss, fig_b_bw, fig_b_scale):
            f(b, out)
    print("zapisano w", out)


if __name__ == "__main__":
    main()
