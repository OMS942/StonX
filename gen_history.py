#!/usr/bin/env python3
"""Generuje output.json z historią ticków [ts, price, seq] dla serwera.

Domyślnie 55 000 ticków (~1.1 MB snapshotu przy 20 B/tick), żeby STONX_SNAP_LIMIT
do 50 000 dawał pełne snapshoty. Ceny z tego samego generatora co serwer (next_price),
ts co --interval sekund kończące się teraz. Słaba rewersja do ceny
bazowej, bo sam generator przez 55k ticków dryfuje do zera.

    python gen_history.py [--ticks 55000] [--interval 0.25] [--seed 1] [--out output.json]
"""
import argparse
import json
import os
import random
import time

os.environ["STONX_HISTORY_FILE"] = "__brak__.json"   # nieistniejący plik -> silnik z pustą historią
from server_core import ExchangeEngine          # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ticks", type=int, default=55_000)
    ap.add_argument("--interval", type=float, default=0.25)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="output.json")
    args = ap.parse_args()

    random.seed(args.seed)
    engine = ExchangeEngine()
    base = price = engine.current_price["StonX"]
    t0 = time.time() - args.ticks * args.interval

    history = []
    for seq in range(1, args.ticks + 1):
        price = engine.next_price(price)
        price = round(price * (base / price) ** 0.01, 5)   # słabe przyciąganie do ceny bazowej (bez dryfu do zera)
        history.append([t0 + seq * args.interval, price, seq])

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(history, f)
    print(f"{args.out}: {len(history)} ticków, ~{len(history) * 20 / 1e6:.2f} MB snapshotu, "
          f"cena końcowa {price:.2f}")


if __name__ == "__main__":
    main()
