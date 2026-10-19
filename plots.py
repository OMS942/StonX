#!/usr/bin/env python3
"""
plot_results.py - wykresy z all_runs.csv / Excela, z kontrolą nad tym,
co jest na osiach i które parametry są przypięte do stałych wartości.

TRYB 1: pojedynczy wykres
  python plot_results.py -f all_runs.csv -x num_clients -y rtt_p95_ms \
      --fix order_freq_s=0.5 --fix snap_freq_s=10 --fix bw_mbps=100 \
      --fix delay=0 --fix loss_percent=0

TRYB 2: cały zestaw wykresów naraz (lista PLOTS poniżej)
  python plot_results.py -f all_runs.csv --batch \
      --fix order_freq_s=0.5 --fix snap_freq_s=10 --fix bw_mbps=100 \
      --fix delay=0 --fix loss_percent=0
  python plot_results.py -f all_runs.csv --batch --only rtt_vs_delay --only load_vs_rtt
  python plot_results.py --list          # lista wykresów z zestawu

Pomocnicze:
  --info      kolumny i wartości parametrów w pliku
  --group P   osobna linia dla każdej wartości parametru P (tryb 1)
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

# ============================================================
# KONFIGURACJA
# ============================================================

# Kolumny opisujące konfigurację (te, które zmieniałeś w testach).
PARAMS = [
    "num_clients",
    "order_freq_s",
    "snap_freq_s",
    "bw_mbps",
    "delay",
    "loss_percent",
]

# Zestaw wykresów dla --batch.
#   name   - nazwa pliku (bez timestampu)
#   x      - kolumna na osi X
#   y      - lista kolumn na osi Y (kilka = kilka linii na jednym wykresie)
#   labels - (opcjonalnie) ładne nazwy linii, w kolejności jak y
#   scale  - (opcjonalnie) mnożnik wartości Y (np. 1e-6: bajty -> MB)
#   ylabel - (opcjonalnie) etykieta osi Y
#   free   - (opcjonalnie) parametry, których NIE przypinamy do stałej
#            (potrzebne, gdy X jest wyliczony z kilku parametrów)
PLOTS = [
    dict(name="rtt_vs_clients_mean", x="num_clients", y=["rtt_mean_ms"],
         ylabel="Średni RTT [ms]"),
    dict(name="rtt_vs_clients_p50", x="num_clients", y=["rtt_p50_ms"],
         ylabel="RTT p50 [ms]"),
    dict(name="rtt_vs_clients_p95", x="num_clients", y=["rtt_p95_ms"],
         ylabel="RTT p95 [ms]"),
    dict(name="rtt_vs_clients_p99", x="num_clients", y=["rtt_p99_ms"],
         ylabel="RTT p99 [ms]"),
    dict(name="rtt_vs_delay", x="delay", y=["rtt_mean_ms", "rtt_p95_ms", "rtt_p99_ms"],
         labels=["średni", "p95", "p99"], ylabel="RTT [ms]"),
    dict(name="loss_vs_lost_packets", x="loss_percent",
         y=["feed_lost_messages", "timeouts"],
         labels=["utracone wiadomości (feed)", "timeouty"], ylabel="liczba [szt.]"),
    dict(name="clients_vs_server_cpu", x="num_clients",
         y=["server_cpu_avg_percent", "server_cpu_max_percent"],
         labels=["średnie", "maksymalne"], ylabel="CPU serwera [%]"),
    dict(name="clients_vs_server_ram", x="num_clients",
         y=["server_ram_avg_bytes", "server_ram_max_bytes"],
         labels=["średni", "maksymalny"], scale=1e-6, ylabel="RAM serwera [MB]"),
    dict(name="clients_vs_throughput", x="num_clients",
         y=["app_tx_bytes_per_s", "app_rx_bytes_per_s"],
         labels=["TX", "RX"], scale=1e-3, ylabel="Przepustowość aplikacji [kB/s]"),
    # obciążenie = liczba zleceń/s oferowana przez wszystkich klientów
    # (num_clients / order_freq_s), więc oba te parametry zostają wolne
    dict(name="load_vs_rtt", x="offered_load_orders_per_s",
         y=["rtt_mean_ms", "rtt_p95_ms"], labels=["średni", "p95"],
         ylabel="RTT [ms]", free=["num_clients", "order_freq_s"]),
]


# ============================================================
# WCZYTYWANIE
# ============================================================

def load(path: Path, sheet) -> pd.DataFrame:
    if path.suffix.lower() in (".csv", ".txt"):
        df = pd.read_csv(path, sep=None, engine="python", encoding="utf-8-sig")
    else:
        df = pd.read_excel(path, sheet_name=sheet if sheet is not None else 0)
    df.columns = [str(c).strip() for c in df.columns]

    # kolumny tekstowe typu "0ms", "50 ms", "1,5", "2%" -> liczby
    for c in df.columns:
        if not pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]):
            cleaned = (
                df[c].astype(str).str.strip()
                .str.replace(r"\s*(ms|mbps|s|%)$", "", regex=True, case=False)
                .str.replace(",", ".", regex=False)
            )
            conv = pd.to_numeric(cleaned, errors="coerce")
            if conv.notna().sum() == df[c].notna().sum():
                df[c] = conv

    # starsze pliki mają delay_ms zamiast delay - scal w jedną kolumnę
    if "delay_ms" in df.columns:
        if "delay" in df.columns:
            df["delay"] = df["delay"].fillna(df["delay_ms"])
        else:
            df["delay"] = df["delay_ms"]

    # przebiegi przerwane odrzucamy
    if "interrupted" in df.columns:
        n0 = len(df)
        df = df[~df["interrupted"].fillna(False).astype(bool)]
        if len(df) < n0:
            print(f"[info] pominięto {n0 - len(df)} przerwanych przebiegów")

    # wyliczone obciążenie: zlecenia/s od wszystkich klientów razem
    if "num_clients" in df.columns and "order_freq_s" in df.columns:
        df["offered_load_orders_per_s"] = df["num_clients"] / df["order_freq_s"]

    return df


def show_info(df: pd.DataFrame, params: list[str]) -> None:
    print(f"Wierszy: {len(df)}\n")
    print("Parametry konfiguracji i ich wartości:")
    for p in params:
        print(f"  {p}: {sorted(df[p].dropna().unique().tolist())}")
    others = [c for c in df.columns if c not in params]
    print("\nPozostałe kolumny (metryki itp.):")
    print("  " + ", ".join(others))


# ============================================================
# STAŁE PARAMETRY
# ============================================================

def parse_fix(items: list[str]) -> dict:
    fixed = {}
    for it in items or []:
        if "=" not in it:
            raise SystemExit(f"--fix musi mieć postać kolumna=wartość, a jest: {it}")
        k, v = it.split("=", 1)
        fixed[k.strip()] = float(v.replace(",", "."))
    return fixed


def resolve_defaults(df, params, fixed, skip=()):
    """Uzupełnia brakujące stałe najczęstszą wartością (i o tym informuje)."""
    fixed = dict(fixed)
    for p in params:
        if p in fixed or p in skip:
            continue
        vals = df[p].dropna()
        if vals.empty:
            continue
        fixed[p] = float(vals.mode().iloc[0])
        if vals.nunique() > 1:
            print(f"[uwaga] '{p}' nie podano w --fix, biorę najczęstszą wartość: "
                  f"{fixed[p]:g} (dostępne: {sorted(vals.unique().tolist())})")
    return fixed


def apply_fixed(df, params, fixed, skip=()):
    mask = pd.Series(True, index=df.index)
    used = {}
    for p in params:
        if p in skip or p not in fixed:
            continue
        mask &= np.isclose(pd.to_numeric(df[p], errors="coerce"), fixed[p])
        used[p] = fixed[p]
    return df[mask], used


# ============================================================
# SKALA LOGARYTMICZNA
# ============================================================

def decide_log(mode: str, values: list, ratio: float, axis: str, min_points: int = 2) -> bool:
    """on/off -> wprost. auto -> log, gdy wszystkie wartości > 0 i max/min >= ratio."""
    if mode == "on":
        return True
    if mode == "off":
        return False
    vals = [v for v in values if v is not None and not pd.isna(v)]
    if len(set(vals)) < min_points:
        return False
    if min(vals) <= 0:          # zera (np. 0 timeoutów) - log nie zadziała
        return False
    if max(vals) / min(vals) >= ratio:
        print(f"[auto] oś {axis}: rozstrzał {max(vals) / min(vals):.0f}x -> skala logarytmiczna "
              f"(wyłączysz przez --log{axis.lower()} off)")
        return True
    return False


# ============================================================
# RYSOWANIE JEDNEGO WYKRESU
# ============================================================

def make_plot(df, params, fixed, x, ys, out: Path, group=None, labels=None,
              scale=1.0, free=(), title=None, xlabel=None, ylabel=None,
              logx="auto", logy="auto", ratio=50.0, no_err=False) -> bool:
    skip = {x, group, *free}
    sub, used = apply_fixed(df, params, fixed, skip)

    if sub.empty or sub[x].nunique() < 2:
        print(f"  [pominięto] {out.stem}: po przypięciu stałych zostało za mało punktów "
              f"({sub[x].nunique() if not sub.empty else 0} wartości X). "
              f"Sprawdź --fix / --info.")
        return False

    print(f"  stałe: {used}")

    keys = [x] + ([group] if group else [])
    fig, ax = plt.subplots(figsize=(7, 4.5))
    all_x, all_y = [], []

    for i, y in enumerate(ys):
        g = sub.groupby(keys)[y].agg(["mean", "std"]).reset_index()
        g["mean"] = g["mean"] * scale
        g["std"] = g["std"] * scale
        name = labels[i] if labels else y

        if group:
            parts = [(f"{name}, {group}={k:g}" if len(ys) > 1 else f"{group}={k:g}", d)
                     for k, d in g.groupby(group)]
        else:
            parts = [(name, g)]

        for label, d in parts:
            d = d.sort_values(x)
            yerr = None if no_err else d["std"].fillna(0)
            ax.errorbar(d[x], d["mean"], yerr=yerr, marker="o", capsize=3, label=label)
            all_x.extend(d[x].tolist())
            all_y.extend(d["mean"].dropna().tolist())

    ax.set_xlabel(xlabel or x)
    ax.set_ylabel(ylabel or (ys[0] if len(ys) == 1 else "wartość"))
    ax.set_title(title or f"{', '.join(ys)} vs {x}")

    if decide_log(logx, all_x, ratio, "X", min_points=3):
        ax.set_xscale("log")
    if decide_log(logy, all_y, ratio, "Y"):
        ax.set_yscale("log")
    else:
        ax.set_ylim(bottom=0)

    ax.margins(x=0.08)
    ax.grid(True, alpha=0.3)
    if len(ys) > 1 or group:
        ax.legend(fontsize=8)

    caption = ", ".join(f"{k}={v:g}" for k, v in used.items())
    if caption:
        fig.text(0.5, -0.01, f"stałe: {caption}", ha="center", fontsize=8, color="gray")

    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"  zapisano: {out}")
    return True


# ============================================================
# MAIN
# ============================================================

def main():
    ap = argparse.ArgumentParser(description="Wykresy z wyników: X vs Y, reszta parametrów stała.")
    ap.add_argument("-f", "--file", help="plik .xlsx / .csv")
    ap.add_argument("--sheet", default=None, help="nazwa arkusza Excela (domyślnie pierwszy)")
    ap.add_argument("-x", help="kolumna na osi X (tryb pojedynczy)")
    ap.add_argument("-y", action="append", help="kolumna na osi Y (można kilka razy)")
    ap.add_argument("--fix", action="append", help="stała wartość parametru: kolumna=wartość")
    ap.add_argument("--group", help="osobna linia dla każdej wartości tego parametru")
    ap.add_argument("--batch", action="store_true", help="generuj cały zestaw PLOTS")
    ap.add_argument("--only", action="append", help="w --batch: tylko wykres o tej nazwie")
    ap.add_argument("--list", action="store_true", help="wypisz wykresy z zestawu i zakończ")
    ap.add_argument("--title", help="własny tytuł")
    ap.add_argument("--xlabel", help="własna etykieta osi X")
    ap.add_argument("--ylabel", help="własna etykieta osi Y")
    ap.add_argument("--logx", choices=["auto", "on", "off"], default="auto")
    ap.add_argument("--logy", choices=["auto", "on", "off"], default="auto")
    ap.add_argument("--log-ratio", type=float, default=50.0,
                    help="auto-log gdy max/min >= tej wartości (domyślnie 50)")
    ap.add_argument("--no-err", action="store_true", help="bez słupków błędu (std)")
    ap.add_argument("-o", "--out", help="plik wyjściowy (tryb pojedynczy)")
    ap.add_argument("--out-dir", default="charts",
                    help="katalog na wykresy (domyślnie charts; w --batch powstaje podkatalog z timestampem)")
    ap.add_argument("--no-timestamp", action="store_true",
                    help="nie dopisuj timestampu (nadpisze istniejące pliki)")
    ap.add_argument("--info", action="store_true", help="wypisz kolumny i wartości, nic nie rysuj")
    a = ap.parse_args()

    if a.list:
        for p in PLOTS:
            print(f"  {p['name']:28s} x={p['x']}  y={', '.join(p['y'])}")
        return

    if not a.file:
        raise SystemExit("Podaj plik: -f wyniki.csv")

    df = load(Path(a.file), a.sheet)
    params = [p for p in PARAMS if p in df.columns]

    if a.info:
        show_info(df, params)
        return

    fixed_user = parse_fix(a.fix)
    for k in fixed_user:
        if k not in df.columns:
            raise SystemExit(f"--fix: brak kolumny '{k}'")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    common = dict(logx=a.logx, logy=a.logy, ratio=a.log_ratio, no_err=a.no_err)

    # ---------------- tryb wsadowy ----------------
    if a.batch:
        selected = [p for p in PLOTS if not a.only or p["name"] in a.only]
        if not selected:
            raise SystemExit("Żaden wykres nie pasuje do --only. Zobacz --list.")

        fixed = resolve_defaults(df, params, fixed_user)
        out_dir = Path(a.out_dir) / (f"batch_{stamp}" if not a.no_timestamp else "batch")
        print(f"\nStałe parametry dla całego zestawu: "
              f"{ {k: f'{v:g}' for k, v in fixed.items()} }")
        print(f"Katalog wyjściowy: {out_dir}\n")

        ok = 0
        for spec in selected:
            print(f"[{spec['name']}]")
            cols = [spec["x"]] + spec["y"]
            missing = [c for c in cols if c not in df.columns]
            if missing:
                print(f"  [pominięto] brak kolumn: {', '.join(missing)}")
                continue
            ok += make_plot(
                df, params, fixed, spec["x"], spec["y"],
                out=out_dir / f"{spec['name']}.png",
                labels=spec.get("labels"), scale=spec.get("scale", 1.0),
                free=spec.get("free", ()), ylabel=spec.get("ylabel"),
                group=a.group, **common,
            )
        print(f"\nGotowe: {ok}/{len(selected)} wykresów w {out_dir}")
        return

    # ---------------- tryb pojedynczy ----------------
    if not a.x or not a.y:
        raise SystemExit("Podaj -x i -y (albo --batch, albo --info, albo --list).")
    for c in [a.x] + a.y + ([a.group] if a.group else []):
        if c not in df.columns:
            raise SystemExit(f"Brak kolumny '{c}'. Dostępne: {', '.join(df.columns)}")

    fixed = resolve_defaults(df, params, fixed_user, skip={a.x, a.group})

    base = a.out or f"{'_'.join(a.y)}_vs_{a.x}{'_by_' + a.group if a.group else ''}.png"
    out = Path(base)
    if out.suffix.lower() not in (".png", ".pdf", ".svg", ".jpg"):
        out = out.with_suffix(out.suffix + ".png")
    if not a.out:
        out = Path(a.out_dir) / out
    if not a.no_timestamp:
        out = out.with_name(f"{out.stem}_{stamp}{out.suffix}")

    make_plot(df, params, fixed, a.x, a.y, out=out, group=a.group,
              title=a.title, xlabel=a.xlabel, ylabel=a.ylabel, **common)


if __name__ == "__main__":
    main()