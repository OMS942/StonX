#!/usr/bin/env python3
"""
analyze_results.py
===================

Zbiera wyniki wszystkich przebiegów eksperymentu (pliki metrics.csv
zapisywane przez run_experiment.py / main.py), skleja je w jedną tabelę,
uśrednia po powtórzeniach (repetition) tej samej konfiguracji i generuje:

  - all_runs.csv           - wszystkie pojedyncze przebiegi, jak leci
  - aggregated_summary.csv - jeden wiersz na konfigurację (mean/std/n)
  - charts/*.png           - wykresy porównawcze
  - report.html            - jedna strona ze wszystkim naraz (tabelki + wykresy)

Użycie:
    python3 analyze_results.py --results-dir results --output-dir report

Zakłada strukturę katalogów taką, jaką tworzy run_tests():
    results/
      exp_c50_bw100_d0ms_l0_order0.5_snap10_20250101_120000/
        run_1/
          metrics.csv
          config.json
          summary.json
          ...
        run_2/
          metrics.csv
          ...
      exp_c100_bw100_.../
        run_1/
          metrics.csv
        ...

Ale skrypt tak naprawdę nie zależy od nazw folderów - po prostu szuka
KAŻDEGO pliku metrics.csv pod --results-dir, więc zadziała też na
płaskiej strukturze (jeden output-dir na przebieg).
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

# ============================================================
# KONFIGURACJA
# ============================================================


if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


# Kolumny, które opisują KONFIGURACJĘ eksperymentu (po tym grupujemy
# powtórzenia). Jeśli dodasz nowy parametr do metrics.csv, dopisz go tu.
CONFIG_COLS = [
    "num_clients",
    "bw_mbps",
    "delay_ms",
    "loss_percent",
    "order_freq_s",
    "snap_freq_s",
    # warianty snapshotów (RUDP-metrics); w starszych wynikach brak -> pomijane
    "variant",
    "snap_transport",
    "cc",
    "fec_k",
    "queue_pkts",
    "snap_limit",
]

# Metryki, które nas interesują na wykresach porównawczych.
# (nazwa_kolumny, ładna etykieta, jednostka)
METRICS = [
    ("rtt_mean_ms", "Średni RTT", "ms"),
    ("rtt_p95_ms", "RTT (p95)", "ms"),
    ("rtt_p99_ms", "RTT (p99)", "ms"),
    ("messages_sent_per_s", "Wysłane wiadomości / s", "msg/s"),
    ("messages_received_per_s", "Odebrane wiadomości / s", "msg/s"),
    ("timeouts", "Liczba timeoutów", "szt."),
    ("feed_lost_messages", "Utracone wiadomości (feed)", "szt."),
    ("feed_duplicates_or_reorders", "Duplikaty / przestawienia", "szt."),
    ("app_tx_bytes_per_s", "Przepustowość TX (aplikacja)", "B/s"),
    ("app_rx_bytes_per_s", "Przepustowość RX (aplikacja)", "B/s"),
    ("server_cpu_avg_percent", "CPU serwera (śr.)", "%"),
    ("clients_cpu_avg_percent", "CPU klienta (śr., na klienta)", "%"),
    ("server_ram_avg_bytes", "RAM serwera (śr.)", "B"),
    ("clients_ram_avg_bytes", "RAM klienta (śr., na klienta)", "B"),
    # RTT per typ (rtt_* wyżej miesza zlecenia, snapshoty, login i discovery)
    ("order_rtt_p50_ms", "RTT zleceń (p50)", "ms"),
    ("order_rtt_p95_ms", "RTT zleceń (p95)", "ms"),
    ("order_rtt_p99_ms", "RTT zleceń (p99)", "ms"),
    ("order_timeouts", "Timeouty zleceń", "szt."),
    # snapshoty
    ("snap_rtt_p50_ms", "Czas pobrania snapshotu (p50)", "ms"),
    ("snap_rtt_p95_ms", "Czas pobrania snapshotu (p95)", "ms"),
    ("snap_goodput_mbps_mean", "Goodput snapshotu", "Mb/s"),
    ("snap_full_completed", "Pobrane snapshoty", "szt."),
    ("snap_full_timeouts", "Timeouty snapshotów", "szt."),
    # RUDP: retransmisje, sterowanie, narzut
    ("rudp_retx", "Retransmisje RUDP", "szt."),
    ("rudp_timeouts", "Timeouty RTO (RUDP)", "szt."),
    ("server_tcp_retrans_segs", "Retransmisje TCP (jądro)", "szt."),
    ("fec_recovered", "Chunki odtworzone z FEC", "szt."),
    ("cwnd_mean", "Średnie okno RUDP", "chunki"),
    ("tcp_cwnd_mean", "Średnie okno TCP", "MSS"),
    ("overhead_retx", "Narzut retransmisji", "×payload"),
    ("overhead_ack", "Narzut ACK", "×payload"),
    ("overhead_fec", "Narzut FEC", "×payload"),
    ("overhead_total", "Narzut całkowity RUDP", "×payload"),
]

PRETTY_CONFIG = {
    "num_clients": "liczba klientów",
    "bw_mbps": "pasmo (Mbps)",
    "delay_ms": "opóźnienie (ms)",
    "loss_percent": "utrata pakietów (%)",
    "order_freq_s": "częst. zleceń (s)",
    "snap_freq_s": "częst. snapshotów (s)",
    "variant": "wariant",
    "snap_transport": "transport snapshotu",
    "cc": "sterowanie oknem",
    "fec_k": "FEC K",
    "queue_pkts": "kolejka (pakiety)",
    "snap_limit": "rozmiar snapshotu (ticki)",
}


# ============================================================
# WCZYTYWANIE DANYCH
# ============================================================

def collect_runs(results_dir: Path) -> pd.DataFrame:
    """Znajduje i skleja wszystkie metrics.csv pod results_dir."""

    paths = sorted(results_dir.rglob("metrics.csv"))

    if not paths:
        raise SystemExit(
            f"Nie znaleziono żadnego pliku metrics.csv pod: {results_dir}"
        )

    frames = []

    for path in paths:
        try:
            df = pd.read_csv(path, sep=";")
        except Exception as e:
            print(f"  [pominięto] {path}: nie udało się wczytać ({e})")
            continue

        df["source_path"] = str(path.parent)
        df["experiment_folder"] = path.parent.parent.name
        frames.append(df)

    all_runs = pd.concat(frames, ignore_index=True, sort=False)

    # Kolumny konfiguracyjne, których może brakować w starszych plikach
    # (np. jeśli ktoś analizuje dane sprzed patcha z delay_ms/repetition).
    for col in CONFIG_COLS + ["repetition", "interrupted"]:
        if col not in all_runs.columns:
            all_runs[col] = pd.NA

    print(f"Wczytano {len(all_runs)} przebiegów z {len(paths)} plików metrics.csv")

    return all_runs


def split_valid_interrupted(all_runs: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rozdziela przebiegi na kompletne i przerwane (interrupted=True)."""

    interrupted_mask = all_runs["interrupted"].fillna(False).astype(bool)

    interrupted = all_runs[interrupted_mask]
    valid = all_runs[~interrupted_mask]

    if len(interrupted) > 0:
        print(
            f"\n[UWAGA] {len(interrupted)} przebiegów oznaczonych jako "
            f"przerwane (interrupted=True) - pomijam je w agregacji:"
        )
        cols = [c for c in CONFIG_COLS + ["repetition", "source_path"] if c in interrupted.columns]
        print(interrupted[cols].to_string(index=False))

    return valid, interrupted


# ============================================================
# AGREGACJA
# ============================================================

def aggregate(valid_runs: pd.DataFrame) -> pd.DataFrame:
    """Grupuje po konfiguracji, liczy mean/std/n dla każdej metryki."""

    group_cols = [c for c in CONFIG_COLS if c in valid_runs.columns]
    metric_cols = [m for m, _, _ in METRICS if m in valid_runs.columns]

    grouped = valid_runs.groupby(group_cols, dropna=False)

    agg_dict = {m: ["mean", "std", "count"] for m in metric_cols}
    summary = grouped.agg(agg_dict)

    summary.columns = [f"{m}_{stat}" for m, stat in summary.columns]
    summary = summary.reset_index()

    # n_runs = ile faktycznie kompletnych powtórzeń wzięliśmy pod uwagę
    # (bierzemy z pierwszej metryki, powinno być spójne)
    if metric_cols:
        summary["n_runs"] = summary[f"{metric_cols[0]}_count"]

    return summary



# ============================================================
# MAIN
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Agreguje wyniki eksperymentów Mininet i generuje tabele + wykresy."
    )
    parser.add_argument(
        "--results-dir", type=str, default="results",
        help="Katalog z wynikami (przeszukiwany rekursywnie w poszukiwaniu metrics.csv)",
    )
    parser.add_argument(
        "--output-dir", type=str, default="report",
        help="Katalog, gdzie zapisać all_runs.csv, aggregated_summary.csv, charts/, report.html",
    )
    args = parser.parse_args()

    results_dir = Path(args.results_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"Szukam metrics.csv pod: {results_dir}\n")
    all_runs = collect_runs(results_dir)

    all_runs_path = output_dir / "all_runs.csv"
    all_runs.to_csv(all_runs_path, sep=";", index=False)
    print(f"\nZapisano: {all_runs_path}")

    valid_runs, interrupted = split_valid_interrupted(all_runs)

    summary = aggregate(valid_runs)
    summary_path = output_dir / "aggregated_summary.csv"
    summary.to_csv(summary_path, sep=";", index=False)
    print(f"Zapisano: {summary_path}")



if __name__ == "__main__":
    main()