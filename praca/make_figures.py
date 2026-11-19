#!/usr/bin/env python3
"""Wykresy do pracy z wyników runner_rudp.py.

    python praca/make_figures.py [--results ../results_rudp] [--out praca/rys]

Warianty C2 i D z serii sprzed poprawki 7e6431f (znacznik czasu po send()) są oznaczone
jako wstępne (linia przerywana / kreskowanie) - po powtórce wystarczy podać nowy katalog.
"""
import argparse
import glob
import json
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
INK, MUTED, GRID = "#1f1f1e", "#6b6b68", "#e6e6e3"
PRELIM = {"C2", "D"}   # przed powtórką po poprawce


def style():
    plt.rcParams.update({
        "font.size": 9, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED,
        "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True,
        "legend.frameon": False, "figure.dpi": 150, "savefig.bbox": "tight",
    })


def load(results):
    rows = []
    for p in glob.glob(f"{results}/E*/*/run_*/metrics.csv"):
        df = pd.read_csv(p, sep=";")
        df["series"] = Path(p).parts[-4]
        df["run_dir"] = str(Path(p).parent)
        rows.append(df)
    return pd.concat(rows, ignore_index=True)


def bar_labels(ax, bars, fmt="{:.0f}"):
    for b in bars:
        h = b.get_height()
        ax.annotate(fmt.format(h), (b.get_x() + b.get_width() / 2, h), xytext=(0, 2),
                    textcoords="offset points", ha="center", va="bottom", fontsize=7, color=INK)


def prelim_note(fig, variants):
    if PRELIM & set(variants):
        fig.text(0.01, -0.02, "C2/D: wyniki wstępne (przed poprawką pomiaru RTT, do powtórzenia)",
                 fontsize=7, color=MUTED)


# ---------------------------------------------------------------- E2

def fig_e2_bars(d, out):
    e = d[(d.series == "E2") & (d.num_clients == 5)]
    vs = [v for v in ["A", "A2", "B", "C", "C2"] if v in set(e.variant)]
    fig, axes = plt.subplots(2, 2, figsize=(7.2, 5.0), sharey="row")
    for col, q in enumerate([40, 1000]):
        for row, (m, title) in enumerate([("order_rtt_p50_ms", "mediana"), ("order_rtt_p99_ms", "P99")]):
            ax = axes[row][col]
            g = e[e.queue_pkts == q].groupby("variant")[m].mean().reindex(vs)
            bars = ax.bar(range(len(vs)), g.values, color=[COLOR[v] for v in vs], width=0.7,
                          edgecolor="white", linewidth=2,
                          hatch=None)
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


# ---------------------------------------------------------------- E1

def fig_e1(d, out):
    e = d[d.series == "E1"]
    vs = [v for v in ["A", "B", "C", "C2", "D"] if v in set(e.variant)]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.3), sharey=True)
    for ax, delay in zip(axes, [10, 50]):
        sub = e[e.delay_ms == delay]
        for v in vs:
            g = sub[sub.variant == v].groupby("loss_percent").snap_rtt_p50_ms.mean() / 1000
            ax.plot(g.index, g.values, color=COLOR[v], marker=MARKER[v], ms=5, lw=1.6,
                    ls="--" if v in PRELIM else "-", label=LABEL[v])
        ax.set_yscale("log")
        ax.set_xlabel("straty pakietów [%]")
        ax.set_title(f"RTT {2 * delay} ms", fontsize=9, color=INK)
    axes[0].set_ylabel("czas pobrania snapshotu, mediana [s]")
    axes[1].legend(fontsize=7, loc="upper left")
    fig.suptitle("E1: czas pobrania snapshotu 200 KB a straty (3 klientów, 10 Mb/s)", fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, vs)
    fig.savefig(out / "e1_snapshot_vs_loss.png")
    plt.close(fig)


# ---------------------------------------------------------------- E3

def fig_e3(d, out):
    e = d[(d.series == "E3") & (d.loss_percent == 0)]
    payload_bits = 1_000_044 * 8
    b = e[e.variant == "B"].copy()
    b["w"] = b.cc.str.split(":").str[1].astype(int)
    b["gp"] = payload_bits / (b.snap_transfer_ms_mean * 1000)
    g = b.groupby("w").agg(gp=("gp", "mean"), p99=("order_rtt_p99_ms", "mean"), retx=("rudp_retx", "mean"))
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.2))
    ws = list(range(1, 270))
    rtt, link = 0.1, 10.0
    axes[0].plot(ws, [min(w * 1187 * 8 / rtt / 1e6, link) for w in ws], color=MUTED, lw=1, ls=":",
                 label="teoria: min(W·chunk/RTT, C)")
    axes[0].plot(g.index, g.gp, color=COLOR["B"], marker=MARKER["B"], ms=6, lw=1.6, label="B: pomiar")
    for w, row in g.iterrows():
        axes[0].annotate(f"{row.gp:.1f}", (w, row.gp), xytext=(4, -10), textcoords="offset points", fontsize=7)
    axes[0].axvline(105, color=MUTED, lw=0.8)
    axes[0].text(110, 4.5, "BDP ≈ 105\nchunków", fontsize=7, color=MUTED)
    axes[0].set_xlabel("okno W [chunki]")
    axes[0].set_ylabel("przepływność transferu [Mb/s]")
    axes[0].legend(fontsize=7, loc="upper left")
    bars = axes[1].bar([str(w) for w in g.index], g.retx, color=COLOR["B"], edgecolor="white", linewidth=2)
    bar_labels(axes[1], bars)
    axes[1].set_xlabel("okno W [chunki]")
    axes[1].set_ylabel("retransmisje / 60 s")
    axes[1].set_title("koszt okna > BDP + kolejka", fontsize=9, color=INK)
    fig.suptitle("E3: okno stałe a iloczyn pasmo × opóźnienie (1 MB, 10 Mb/s, RTT 100 ms, 0% strat)",
                 fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "e3_window_bdp.png")
    plt.close(fig)


# ---------------------------------------------------------------- E4

def fig_e4(d, out):
    e = d[(d.series == "E4") & (d.loss_percent == 5)]
    e = e.assign(k=e.fec_k.fillna(0).astype(int))
    g = e.groupby("k").agg(fec=("overhead_fec", "mean"), retx=("overhead_retx", "mean"),
                           p50=("snap_rtt_p50_ms", "mean"))
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.1))
    x = [str(k) if k else "bez FEC" for k in g.index]
    bars = axes[0].bar(x, g.fec * 100, color=COLOR["D"], edgecolor="white", linewidth=2, label="parity")
    bars2 = axes[0].bar(x, g.retx * 100, bottom=g.fec * 100, color="#a3a3a0", edgecolor="white",
                        linewidth=2, label="retransmisje")
    axes[0].set_ylabel("narzut [% danych użytecznych]")
    axes[0].set_xlabel("K (chunki na 1 parity)")
    axes[0].legend(fontsize=7)
    bars = axes[1].bar(x, g.p50 / 1000, color=COLOR["D"], edgecolor="white", linewidth=2, hatch="///")
    bar_labels(axes[1], bars, "{:.1f}")
    axes[1].set_ylabel("czas pobrania, mediana [s]")
    axes[1].set_xlabel("K")
    fig.suptitle("E4: FEC XOR przy 5% strat (RTT 100 ms) — narzut a czas pobrania", fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, ["D"])
    fig.savefig(out / "e4_fec.png")
    plt.close(fig)


# ---------------------------------------------------------------- E5

def fig_e5(d, out):
    e = d[d.series == "E5"]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.1))
    for v in ["A", "C2"]:
        g = e[e.variant == v].groupby("num_clients").agg(cpu=("server_cpu_avg_percent", "mean"),
                                                         p99=("order_rtt_p99_ms", "mean"))
        kw = dict(color=COLOR[v], marker=MARKER[v], ms=5, lw=1.6, ls="--" if v in PRELIM else "-", label=LABEL[v])
        axes[0].plot(g.index, g.cpu, **kw)
        axes[1].plot(g.index, g.p99, **kw)
    axes[0].set_ylabel("CPU procesu serwera, średnio [%]")
    axes[1].set_ylabel("RTT zleceń P99 [ms]")
    for ax in axes:
        ax.set_xlabel("liczba klientów")
    axes[0].legend(fontsize=7)
    fig.suptitle("E5: koszt obliczeniowy RUDP w Pythonie a opóźnienie zleceń (100 Mb/s)", fontsize=9.5)
    fig.tight_layout()
    prelim_note(fig, ["C2"])
    fig.savefig(out / "e5_cpu.png")
    plt.close(fig)


# ---------------------------------------------------------------- E6

def fig_e6(results, out):
    rows = []
    for run in glob.glob(f"{results}/E6/*/run_*"):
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(Path(__file__).resolve().parents[1] / "results_rudp"))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "rys"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    style()
    d = load(args.results)
    for f in (fig_e2_bars, fig_e2_timeline, fig_e1, fig_e3, fig_e4, fig_e5):
        f(d, out)
    fig_e6(args.results, out)
    print("zapisano w", out)


if __name__ == "__main__":
    main()
