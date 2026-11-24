#!/usr/bin/env python3
"""Wykresy rozdziału 7 (bezpieczeństwo) z results_sec/ (runner_sec.py, serie S1-S4 i R).

    python praca/make_figures_sec.py [--results ../results_sec] [--out praca/rys]

Rys. 7.1 koszt TLS + scrypt (seria R), 7.2 optimistic ACK (S3), 7.3 ataki na dostępność (S4).
Wartości = średnia z powtórzeń; słupki błędu = min-max.
"""
import argparse
import glob
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from make_figures import INK, MUTED, NEUTRAL, style  # noqa: E402

ACCENT = "#2a78d6"   # ta sama niebieska co wariant A w rozdziale 6
LIGHT = "#9cc1ea"    # jaśniejszy odcień tej samej barwy (kolejność: brak < częściowa < pełna obrona)


def load(results):
    rows = []
    for p in glob.glob(f"{results}/*/*/run_*/metrics.csv"):
        df = pd.read_csv(p, sep=";")
        df["series"] = Path(p).parts[-4]
        rows.append(df)
    d = pd.concat(rows, ignore_index=True)
    for c in ("tls", "rudp_auth", "rate_limit", "detect"):
        d[c] = d[c].astype(str).str.lower().isin(["true", "1", "1.0"])
    d["attack"] = d["attack"].fillna("none").replace("", "none")
    return d


def agg(df, col):
    g = df[col]
    return g.mean(), g.mean() - g.min(), g.max() - g.mean()


def bars(ax, x, vals, color, width, label=None):
    m = [v[0] for v in vals]
    err = [[v[1] for v in vals], [v[2] for v in vals]]
    ax.bar(x, m, width, color=color, label=label, yerr=err, ecolor=MUTED, capsize=2, linewidth=0)
    return [v[0] + v[2] for v in vals]   # górny koniec wąsa: tu stawiamy etykietę wartości


def fig_tls(d, out):
    r = d[(d.series == "R") & ~d.detect & (d.delay_ms == 10) & (d.pw_hash.astype(bool) == d.tls)]   # TLS zawsze z scrypt
    clients = sorted(r.num_clients.unique())
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.2, 2.8))
    w = 0.38
    for i, (tls, col, lab) in enumerate([(False, NEUTRAL, "bez TLS"), (True, ACCENT, "TLS 1.3 + scrypt")]):
        vals = [agg(r[(r.num_clients == c) & (r.tls == tls)], "server_cpu_avg_percent") for c in clients]
        top = bars(a1, [j + (i - 0.5) * w for j in range(len(clients))], vals, col, w, lab)
        for j, (v, t) in enumerate(zip(vals, top)):
            a1.text(j + (i - 0.5) * w, t + 0.2, f"{v[0]:.1f}", ha="center", fontsize=7, color=INK)
    a1.set_xticks(range(len(clients)), [str(c) for c in clients])
    a1.set_xlabel("liczba klientów")
    a1.set_ylabel("CPU serwera [%]")
    a1.set_title("Średnie zużycie CPU serwera", fontsize=9, color=INK, loc="left")
    a1.legend(fontsize=7, loc="upper left")

    t = r[r.tls]
    vals = [agg(t[t.num_clients == c], "cli_tls_handshake_ms_mean") for c in clients]
    top = bars(a2, range(len(clients)), vals, ACCENT, 0.5)
    for j, (v, t) in enumerate(zip(vals, top)):
        a2.text(j, t + 5, f"{v[0]:.0f}", ha="center", fontsize=7, color=INK)
    a2.axhline(20, color=MUTED, lw=0.8, ls="--", label="RTT sieci = 20 ms")
    a2.legend(fontsize=7, loc="upper left")
    a2.set_xticks(range(len(clients)), [str(c) for c in clients])
    a2.set_xlabel("liczba klientów")
    a2.set_ylabel("handshake TLS u klienta [ms]")
    a2.set_title("Czas handshake'u TLS", fontsize=9, color=INK, loc="left")
    fig.tight_layout()
    fig.savefig(out / "rys7_1_tls_koszt.png")
    plt.close(fig)


def fig_optack(d, out):
    s = d[(d.series == "S3") & (d.variant.isin(["C", "C2"])) & (d.snap_freq_s == 10)]
    cases = [("bez ataku", lambda x: x.attack == "none"),
             ("optack", lambda x: (x.attack == "optack") & ~x.rudp_auth),
             ("optack +\nuwierz. ACK", lambda x: (x.attack == "optack") & x.rudp_auth)]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(7.2, 2.8))
    w = 0.38
    for i, (v, col) in enumerate([("C", LIGHT), ("C2", ACCENT)]):
        sv = s[s.variant == v]
        # bez ataku nie ma podziału na fazy: RTT p50 całego przebiegu (start nie wpływa na medianę)
        rtt = [agg(sv[f(sv)], "order_rtt_p50_ms" if n == "bez ataku" else "cli_order_rtt_p50_atk")
               for n, f in cases]
        cpu = [agg(sv[f(sv)], "server_cpu_avg_percent") for n, f in cases]
        xs = [j + (i - 0.5) * w for j in range(len(cases))]
        for ax, vals, fmt in ((a1, rtt, "{:.0f}"), (a2, cpu, "{:.0f}")):
            top = bars(ax, xs, vals, col, w, f"wariant {v}")
            for x, val, t in zip(xs, vals, top):
                ax.text(x, t * 1.02 + 1, fmt.format(val[0]), ha="center", fontsize=7, color=INK)
    for ax in (a1, a2):
        ax.set_xticks(range(len(cases)), [n for n, _ in cases])
    a1.set_ylabel("RTT zleceń ofiar, mediana [ms]")
    a1.set_title("Opóźnienie zleceń uczciwych klientów", fontsize=9, color=INK, loc="left")
    a2.set_ylabel("CPU serwera [%]")
    a2.set_title("Obciążenie serwera", fontsize=9, color=INK, loc="left")
    a1.legend(fontsize=7, loc="upper right")
    fig.tight_layout()
    fig.savefig(out / "rys7_2_optack.png")
    plt.close(fig)


def fig_dos(d, out):
    s = d[(d.series == "S4") & (d.attack != "none")]
    attacks = [("flood", "zalew\n(4 połączenia)"), ("multiconn", "zalew rozproszony\n(100 połączeń)"),
               ("bruteforce", "brute force\nhaseł")]
    defs = [("brak obrony", NEUTRAL, lambda x: ~x.rate_limit),
            ("token bucket", LIGHT, lambda x: x.rate_limit & ~x.detect),
            ("token bucket + CUSUM", ACCENT, lambda x: x.rate_limit & x.detect)]
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    w = 0.26
    for i, (lab, col, f) in enumerate(defs):
        xs = [j + (i - 1) * w for j in range(len(attacks))]
        vals = [agg(s[(s.attack == a) & f(s)], "cli_order_rtt_p50_atk") for a, _ in attacks]
        top = bars(ax, xs, vals, col, w, lab)
        for x, val, t in zip(xs, vals, top):
            y = val[0]
            ax.text(x, t * 1.08, f"{y / 1000:.1f} s" if y >= 1000 else f"{y:.0f}", ha="center", fontsize=7,
                    color=INK)
    pre = s.cli_order_rtt_p50_pre.mean()
    ax.axhline(pre, color=MUTED, lw=0.8, ls="--", label=f"przed atakiem ≈ {pre:.0f} ms")
    ax.set_yscale("log")
    ax.set_ylim(100, 300000)
    ax.set_xticks(range(len(attacks)), [n for _, n in attacks])
    ax.set_ylabel("RTT zleceń ofiar w trakcie ataku,\nmediana [ms, skala log.]")
    ax.legend(fontsize=7, loc="upper right", ncol=2)
    fig.tight_layout()
    fig.savefig(out / "rys7_3_dos.png")
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results_sec")
    ap.add_argument("--out", default="praca/rys")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    style()
    d = load(a.results)
    fig_tls(d, out)
    fig_optack(d, out)
    fig_dos(d, out)
    print("zapisano", *sorted(p.name for p in out.glob("rys7_*.png")))


if __name__ == "__main__":
    main()
