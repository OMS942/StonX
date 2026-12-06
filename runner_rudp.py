#!/usr/bin/env python3
"""Serie eksperymentów RUDP (E0-E7) - porównanie wariantów transmisji snapshotów.

    sudo python runner_rudp.py --series E2 --reps 3
    sudo python runner_rudp.py --series all --reps 3
    python runner_rudp.py --series all --dry-run          # lista przebiegów + szacowany czas

Warianty (run_experiment.VARIANTS):
    A  = TCP, wspólne połączenie ze zleceniami     A2 = TCP, osobne połączenie (bez HOL)
    B  = RUDP, stałe okno fixed:16                  C  = RUDP, AIMD stratowe (aimd:4)
    C2 = RUDP, AIMD opóźnieniowe (daimd:4)          D  = C2 + FEC XOR K=8
Rozmiar snapshotu: snap_limit ticków x 20 B (1000 ~ 20 KB, 10000 ~ 200 KB, 50000 ~ 1 MB).
Wymaga output.json z gen_history.py (>= 50 000 ticków).
"""
import argparse
import itertools

from runner import run_tests

RESULTS_ROOT = "results_rudp"
DURATION = 60
RUN_OVERHEAD_S = 20          # start/stop Minineta - do szacowania czasu

COMMON = dict(order_freq=0.1, duration=DURATION)


def E0():
    """Poprawność i koszt bazowy: brak strat, szerokie łącze -> RUDP nie ma przewagi, widać narzut i CPU."""
    for v in ["A", "B", "C2"]:
        yield dict(num_clients=1, bw=100, delay="10ms", loss=0, snap_freq=2, queue=100,
                   snap_limit=10000, variant=v)


def E1():
    """Losowe straty x RTT: TCP/AIMD stratowe tną okno (Mathis ~ 1/(RTT*sqrt(p))), daimd i FEC nie."""
    for loss, delay, v in itertools.product([0, 1, 2, 5, 10], ["10ms", "50ms"], ["A", "B", "C", "C2", "D"]):
        yield dict(num_clients=3, bw=10, delay=delay, loss=loss, snap_freq=2, queue=100,
                   snap_limit=10000, variant=v)


def E2():
    """Kolejkowanie / bufferbloat: wpływ dużych transferów na RTT zwykłych zleceń (główny scenariusz)."""
    for queue, clients, v in itertools.product([40, 1000], [5, 10], ["A", "A2", "B", "C", "C2"]):
        yield dict(num_clients=clients, bw=10, delay="10ms", loss=0, snap_freq=1, queue=queue,
                   snap_limit=10000, variant=v)


def E3():
    """Okno a BDP: --delay 50ms jest jednokierunkowe -> RTT 100 ms, BDP = 10 Mb/s x 100 ms ~ 125 KB ~ 105 chunków.
    Okno < BDP marnuje łącze, okno > BDP buduje kolejkę (przy queue 1000 nawet ~1.2 s)."""
    for loss in [0, 2]:
        for cc in ["fixed:16", "fixed:64", "fixed:128", "fixed:256"]:
            yield dict(num_clients=1, bw=10, delay="50ms", loss=loss, snap_freq=2, queue=1000,
                       snap_limit=50000, variant="B", cc=cc)
        for v in ["C", "C2", "A"]:
            yield dict(num_clients=1, bw=10, delay="50ms", loss=loss, snap_freq=2, queue=1000,
                       snap_limit=50000, variant=v)


def E4():
    """FEC: stały narzut 1/K vs odzysk bez retransmisji; XOR odzyskuje tylko blok z <= 1 stratą."""
    for loss in [1, 5, 10]:
        yield dict(num_clients=3, bw=10, delay="50ms", loss=loss, snap_freq=2, queue=100,
                   snap_limit=10000, variant="C2")
        for k in [4, 8, 16]:
            yield dict(num_clients=3, bw=10, delay="50ms", loss=loss, snap_freq=2, queue=100,
                       snap_limit=10000, variant="D", fec_k=k)


def E5():
    """Skalowalność i koszt CPU: RUDP w Pythonie (wątek na transfer, pętla per chunk) vs TCP w jądrze."""
    for clients, v in itertools.product([5, 10, 20, 50], ["A", "C2"]):
        yield dict(num_clients=clients, bw=100, delay="10ms", loss=0, snap_freq=2, queue=100,
                   snap_limit=10000, variant=v)


def E6():
    """Współistnienie z TCP: połowa klientów A, połowa RUDP. daimd ustępuje TCP (cecha LEDBAT), aimd konkuruje."""
    for mix in ["A,C2", "A,C"]:
        yield dict(num_clients=6, bw=10, delay="10ms", loss=0, snap_freq=1, queue=1000,
                   snap_limit=10000, mix=mix)


def E7():
    """Rozmiar snapshotu: krótkie transfery kończą się przed reakcją sterowania -> zysk rośnie z rozmiarem."""
    for limit, v in itertools.product([1000, 10000, 50000], ["A", "C2", "D"]):
        yield dict(num_clients=5, bw=10, delay="10ms", loss=2, snap_freq=2, queue=1000,
                   snap_limit=limit, variant=v)


def E8():
    """Linie odniesienia dla bufferbloat (warunki E2, kolejka 1000): fq_codel na wąskim gardle i TCP BBR.

    Pytanie: czy to samo co daje C2 (krótka kolejka) osiąga się bez własnego transportu - w sieci (AQM)
    albo w jądrze (BBR). fq_codel izoluje przepływy, więc powinien pomóc A2, ale nie A (HOL w jednym połączeniu).
    Przy --aqm całe opóźnienie leży na łączach klientów (RTT jak w E2); przebiegi tylko z BBR mają topologię E2.
    Punkt odniesienia bez AQM i z CUBIC: A, A2, C2 z E2 (5 klientów, kolejka 1000).
    """
    base = dict(num_clients=5, bw=10, delay="10ms", loss=0, snap_freq=1, queue=1000, snap_limit=10000)
    for v in ["A", "A2", "C2"]:
        yield dict(base, variant=v, aqm="fq_codel")
    for v in ["A", "A2"]:
        yield dict(base, variant=v, tcp_cc="bbr")
    yield dict(base, variant="A2", aqm="fq_codel", tcp_cc="bbr")


SERIES = {f.__name__: f for f in (E0, E1, E2, E3, E4, E5, E6, E7, E8)}
ORDER = ["E0", "E2", "E1", "E3", "E4", "E7", "E5", "E6", "E8"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--series", default="E0", help="E0..E7, lista po przecinku albo 'all'")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--variants", default="",
                    help="Tylko konfiguracje z tymi wariantami, np. 'C2,D' (mix 'A,C2' też pasuje do C2)")
    ap.add_argument("--out", default=RESULTS_ROOT, help="Katalog wyników (np. results_rudp_v2 przy powtórce)")
    args = ap.parse_args()

    names = ORDER if args.series == "all" else args.series.split(",")
    total = 0
    for name in names:
        configs = list(SERIES[name]())
        if args.variants:
            want = set(args.variants.split(","))
            configs = [c for c in configs
                       if want & set((c.get("mix") or c.get("variant", "")).split(","))]
        total += len(configs) * args.reps
        print(f"# {name}: {len(configs)} konfiguracji x {args.reps} powt. - {SERIES[name].__doc__}")
        for cfg in configs:
            if args.dry_run:
                print("   ", cfg)
            else:
                run_tests(**COMMON, **cfg, num_runs=args.reps, results_root=f"{args.out}/{name}")
    hours = total * (DURATION + RUN_OVERHEAD_S) / 3600
    print(f"# razem {total} przebiegów, ~{hours:.1f} h")


if __name__ == "__main__":
    main()
