#!/usr/bin/env python3
"""Seria F: naprawa strat w strumieniu cen (multicast UDP).

    python runner_feed.py --dry-run
    sudo python runner_feed.py --series all --reps 3        # ~84 przebiegi, ~1,9 h

Warianty (te same metryki, kolumny feed_* w metrics.csv z feed_metrics.py):
  brak  - luki nie są uzupełniane (--no-feed-nack), strata widoczna dla aplikacji,
  NACK  - klient żąda brakujących seq po TCP (Selective Repeat sterowany przez odbiorcę),
  R3    - FEC przez powtórzenie: datagram niesie tick + 3 poprzednie, NACK jako zapas,
  X4    - FEC XOR: parzystość co 4 ticki, odtwarza 1 stratę w bloku, NACK jako zapas.
Snapshoty okresowe wyłączone (snap_freq=0): jedyne snapshoty to logowanie i NACK, po TCP (wariant A).
F1: straty 0-10% przy RTT 20 ms. F2: RTT 100 i 200 ms przy 2% strat (NACK skaluje się z RTT, FEC nie).
"""
import sys

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

import argparse
import itertools

from runner import run_tests

RESULTS_ROOT = "results_feed"
DURATION = 60
RUN_OVERHEAD_S = 20

COMMON = dict(num_clients=10, order_freq=0.1, snap_freq=0, duration=DURATION, bw=10, queue=100, variant="A")

FEED_VARIANTS = {
    "brak": dict(no_feed_nack=True),
    "NACK": dict(),
    "R3": dict(feed_fec="rep:3"),
    "X4": dict(feed_fec="xor:4"),
}


def F1():
    """Losowe straty 0/1/2/5/10% na każdym łączu, delay 10 ms (RTT 20 ms), 10 klientów."""
    for loss, v in itertools.product([0, 1, 2, 5, 10], FEED_VARIANTS):
        yield dict(delay="10ms", loss=loss, **FEED_VARIANTS[v])


def F2():
    """Wpływ RTT przy 2% strat: delay 50 i 100 ms (RTT 100 i 200 ms); RTT 20 ms jest w F1."""
    for delay, v in itertools.product(["50ms", "100ms"], FEED_VARIANTS):
        yield dict(delay=delay, loss=2, **FEED_VARIANTS[v])


SERIES = {f.__name__: f for f in (F1, F2)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--series", default="all", help="F1, F2, lista po przecinku albo 'all'")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=RESULTS_ROOT)
    args = ap.parse_args()

    names = list(SERIES) if args.series == "all" else args.series.split(",")
    total = 0
    for name in names:
        configs = list(SERIES[name]())
        total += len(configs) * args.reps
        print(f"# {name}: {len(configs)} konfiguracji x {args.reps} powt. - {SERIES[name].__doc__}")
        for cfg in configs:
            if args.dry_run:
                print("   ", cfg)
            else:
                run_tests(**{**COMMON, **cfg}, num_runs=args.reps, results_root=f"{args.out}/{name}")
    print(f"# razem {total} przebiegów, ~{total * (DURATION + RUN_OVERHEAD_S) / 3600:.1f} h")


if __name__ == "__main__":
    main()
