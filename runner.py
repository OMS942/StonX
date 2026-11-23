# runner.py
import subprocess
import os
import sys
from datetime import datetime

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')


def run_tests(num_clients, bw, delay, loss, order_freq=0.5, snap_freq=10, num_runs=1,
              results_root="results", **snapshot_args):
    """
    Uruchamia serię testów dla zadanej konfiguracji sieciowej i liczby klientów.

    snapshot_args (opcjonalne, gałąź RUDP-metrics): variant, mix, cc, fec_k, queue, snap_limit, duration
    -> przekazywane do run_experiment.py jako --variant, --mix, --cc, --fec-k, --queue, --snap-limit, --duration.
    """
    # Znacznik czasu dla konkretnej serii
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    # Przejrzysta nazwa folderu na podstawie parametrów
    exp_name = f"exp_c{num_clients}_bw{bw}_d{delay}_l{loss}_order{order_freq}_snap{snap_freq}"
    for key, value in snapshot_args.items():
        if value not in (None, "", False):
            exp_name += f"_{key}{str(value).replace(':', '').replace(',', '+')}"
    base_results_dir = os.path.join(results_root, f"{exp_name}_{timestamp}")

    print(f"=== Rozpoczynam serię: {exp_name} ===")
    print(f"Klienci: {num_clients} | Sieć: {bw}Mbps, {delay}, {loss}% utraty")
    print(f"Liczba powtórzeń: {num_runs}\n")

    for run_id in range(1, num_runs + 1):
        run_output_dir = os.path.join(base_results_dir, f"run_{run_id}")

        cmd = [
            "python", "run_experiment.py",
            "--num-clients", str(num_clients),
            "--bw", str(bw),
            "--delay", delay,
            "--loss", str(loss),
            "--order_freq", str(order_freq),
            "--snap_freq", str(snap_freq),
            "--output-dir", run_output_dir,
            "--repetition", str(run_id),
        ]
        for key, value in snapshot_args.items():
            if value is True:            # flagi typu --tls / --pw-hash
                cmd.append(f"--{key.replace('_', '-')}")
            elif value not in (None, "", False):
                cmd += [f"--{key.replace('_', '-')}", str(value)]

        print(f"  -> Uruchamiam powtórzenie {run_id}/{num_runs}...")
        try:
            subprocess.run(cmd, check=True)
            print(f"  <- Zakończono powtórzenie {run_id}. Wyniki w: {run_output_dir}")
        except subprocess.CalledProcessError as e:
            print(f"  [BŁĄD] Awaria podczas uruchamiania powtórzenia {run_id}. Kod błędu: {e.returncode}")
            break

    print(f"=== Zakończono serię: {exp_name} ===\n" + "-" * 40 + "\n")


if __name__ == "__main__":
    # ============================================================
    # 1. BASELINE — punkt odniesienia
    # ============================================================

    BASELINE = {
        "bw": 100,
        "delay": "0ms",
        "loss": 0,
        "order_freq": 0.5,
        "snap_freq": 10,
    }

    run_tests(
        num_clients=5,
        **BASELINE
    )

    # ============================================================
    # 2. WPŁYW LICZBY KLIENTÓW
    #
    # Wykresy:
    #   - RTT vs liczba klientów
    #   - RTT p95 vs liczba klientów
    #   - throughput vs liczba klientów
    #   - CPU vs liczba klientów
    #   - RAM vs liczba klientów
    #   - błędy vs liczba klientów
    #
    # Wszystkie pozostałe parametry = baseline
    # ============================================================

    clients_to_test = [1, 5, 10, 20, 50, 100]

    for c in clients_to_test:
        run_tests(
            num_clients=c,
            **BASELINE
        )

    # ============================================================
    # 3. WPŁYW OPÓŹNIENIA
    #
    # Wykres:
    #   delay → RTT
    #   delay → RTT p95
    #   delay → throughput
    #   delay → CPU
    #
    # ============================================================

    delays_to_test = [
        "0ms",
        "10ms",
        "25ms",
        "50ms",
        "75ms",
        "100ms",
        "150ms",
        "200ms",
    ]

    for delay in delays_to_test:
        run_tests(
            num_clients=5,
            bw=100,
            delay=delay,
            loss=0,
            order_freq=0.5,
            snap_freq=10
        )

    # ============================================================
    # 4. WPŁYW STRAT PAKIETÓW
    #
    # Wykres:
    #   loss → RTT
    #   loss → RTT p95
    #   loss → packet loss rzeczywisty
    #   loss → throughput
    #   loss → liczba błędów
    #
    # ============================================================

    loss_to_test = [
        0,
        0.1,
        0.5,
        1,
        2,
        5,
        10,
    ]

    for loss in loss_to_test:
        run_tests(
            num_clients=5,
            bw=100,
            delay="0ms",
            loss=loss,
            order_freq=0.5,
            snap_freq=10
        )

    # ============================================================
    # 5. KOMBINACJA OPÓŹNIENIA I STRAT
    #
    # Wykresy typu heatmap:
    #
    #             loss
    #             0  1  2  5
    # delay  0
    #       25
    #       50
    #       100
    #
    # Można analizować:
    #   - RTT
    #   - RTT p95
    #   - throughput
    #   - packet loss
    # ============================================================

    network_conditions = [
        ("0ms", 0),
        ("0ms", 1),
        ("0ms", 2),
        ("0ms", 5),

        ("25ms", 0),
        ("25ms", 1),
        ("25ms", 2),
        ("25ms", 5),

        ("50ms", 0),
        ("50ms", 1),
        ("50ms", 2),
        ("50ms", 5),

        ("100ms", 0),
        ("100ms", 1),
        ("100ms", 2),
        ("100ms", 5),
    ]

    for delay, loss in network_conditions:
        run_tests(
            num_clients=5,
            bw=100,
            delay=delay,
            loss=loss,
            order_freq=0.5,
            snap_freq=10
        )

    # ============================================================
    # 6. WPŁYW CZĘSTOTLIWOŚCI ZLECEŃ
    #
    # Wykresy:
    #   order_freq → RTT
    #   order_freq → throughput
    #   order_freq → CPU
    #   order_freq → RAM
    #   order_freq → errors
    #
    # ============================================================

    order_freqs = [
        0.001,
        0.005,
        0.01,
        0.05,
        0.1,
        0.5,
        1,
        2,
        5,
        10,
    ]

    for freq in order_freqs:
        run_tests(
            num_clients=5,
            bw=100,
            delay="0ms",
            loss=0,
            order_freq=freq,
            snap_freq=10
        )

    # ============================================================
    # 7. WPŁYW CZĘSTOTLIWOŚCI ZLECEŃ PRZY DUŻEJ LICZBIE KLIENTÓW
    #
    # Wykres:
    #   order_freq → RTT dla różnych liczby klientów
    #
    # Dzięki temu można zrobić np.:
    #
    #       RTT
    #        │           ● 100 klientów
    #        │       ●
    #        │   ●
    #        │          ● 50
    #        │      ●
    #        │  ●
    #        │________________ order_freq
    #
    # ============================================================

    high_load_clients = [20, 50, 100]
    high_load_order_freqs = [
        0.001,
        0.005,
        0.01,
        0.05,
        0.1,
        0.5,
        1,
        2,
        5,
    ]

    for c in high_load_clients:
        for freq in high_load_order_freqs:
            run_tests(
                num_clients=c,
                bw=100,
                delay="0ms",
                loss=0,
                order_freq=freq,
                snap_freq=10
            )

    # ============================================================
    # 8. WPŁYW CZĘSTOTLIWOŚCI SNAPSHOTÓW
    #
    # Wykres:
    #   snap_freq → CPU
    #   snap_freq → RAM
    #   snap_freq → throughput
    #   snap_freq → RTT
    #
    # ============================================================

    snap_freqs = [
        0.1,
        0.5,
        1,
        2,
        5,
        10,
        20,
        30,
        60,
    ]

    for freq in snap_freqs:
        run_tests(
            num_clients=5,
            bw=100,
            delay="0ms",
            loss=0,
            order_freq=0.5,
            snap_freq=freq
        )

    # ============================================================
    # 9. SNAPSHOTY PRZY DUŻYM OBCIĄŻENIU
    #
    # Wykresy:
    #   snap_freq → CPU
    #   snap_freq → RAM
    #   snap_freq → RTT
    #
    # osobno dla 20 / 50 / 100 klientów
    # ============================================================

    snapshot_clients = [20, 50, 100]

    for c in snapshot_clients:
        for freq in snap_freqs:
            run_tests(
                num_clients=c,
                bw=100,
                delay="0ms",
                loss=0,
                order_freq=5,
                snap_freq=freq
            )

    # ============================================================
    # 10. WPŁYW PRZEPUSTOWOŚCI
    #
    # Bardzo warto mieć do pracy.
    #
    # Wykres:
    #   bandwidth → RTT
    #   bandwidth → throughput
    #   bandwidth → packet loss
    #   bandwidth → CPU
    #
    # ============================================================

    bandwidths = [
        1,
        5,
        10,
        25,
        50,
        100,
    ]

    for bw in bandwidths:
        run_tests(
            num_clients=5,
            bw=bw,
            delay="10ms",
            loss=0,
            order_freq=0.5,
            snap_freq=10
        )

    # ============================================================
    # 11. PRZEPUSTOWOŚĆ PRZY DUŻYM OBCIĄŻENIU
    #
    # Pozwala pokazać moment, w którym sieć zaczyna być
    # wąskim gardłem.
    # ============================================================

    for bw in [1, 5, 10, 25, 50, 100]:
        run_tests(
            num_clients=20,
            bw=bw,
            delay="10ms",
            loss=0,
            order_freq=5,
            snap_freq=10
        )