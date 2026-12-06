#!/usr/bin/env python3

import sys

# Mininet/VM z locale C: polskie znaki w print/info -> UnicodeEncodeError
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, 'reconfigure'):
        _s.reconfigure(encoding='utf-8')

from mininet.net import Mininet
from mininet.node import Host, OVSSwitch,OVSBridge
from mininet.link import TCLink
from mininet.cli import CLI
from mininet.log import setLogLevel, info
from mininet.clean import cleanup
from mininet.link import Intf
from mininet.log import setLogLevel

from pathlib import Path
from datetime import datetime
from collections import defaultdict
import csv
import json
import math
import os
import signal
import statistics
import subprocess
import time
import psutil
import argparse

import rudp_metrics
import feed_metrics
import security_metrics

setLogLevel('info')

# ============================================================
# ŚCIEŻKI
# ============================================================

BASE_DIR = Path(__file__).resolve().parent
RESULTS_DIR = BASE_DIR / "results"

VENV_PYTHON = "/home/mininet/venv/bin/python3"
CLIENT_SCRIPT = BASE_DIR / "client.py"
SERVER_SCRIPT = BASE_DIR / "server_net.py"


# ============================================================
# KONFIGURACJA TESTU
# ============================================================

NUM_CLIENTS = 10

SERVER_IP = "10.0.0.250/24"

CLIENT_PARAMS = {
    "order_freq": 1.0,
    "snap_freq": 10.0,
}

NETWORK = {
    "bw": 100,       # Mbps
    "delay": "0ms",
    "loss": 0,        # %
}

TEST_DURATION = 60

# Co ile sekund pobierać CPU/RAM/RX/TX.
RESOURCE_SAMPLE_INTERVAL = 0.5

# Timeout odpowiedzi po stronie klienta.
CLIENT_REQUEST_TIMEOUT = 5.0

# True = po uruchomieniu sieci otwiera się CLI Minineta.
OPEN_CLI_BEFORE_TEST = False

# Zakres multicastowy używany przez klienta/serwer.
MULTICAST_CIDR = "224.0.0.0/4"


# ============================================================
# POMOCNICZE
# ============================================================

def start_ovs_switch_batched(switch, controllers, batch_size=25):
    """Startuje OVSSwitch, ale dodaje jego porty do mostu w mniejszych
    paczkach zamiast jednej mega-transakcji ovs-vsctl."""

    real_intf_list = switch.intfList

    switch.intfList = lambda: []
    try:
        switch.start(controllers)
    finally:
        switch.intfList = real_intf_list

    port_intfs = [
        intf for intf in switch.intfList()
        if switch.ports.get(intf) and not intf.IP()
    ]

    info(
        f"\n    (dodaję {len(port_intfs)} portów do {switch.name} "
        f"w paczkach po {batch_size})\n"
    )

    for start_idx in range(0, len(port_intfs), batch_size):
        batch = port_intfs[start_idx:start_idx + batch_size]

        parts = []
        for intf in batch:
            port = switch.ports[intf]
            parts.append(
                f'-- add-port {switch} {intf} '
                f'-- set Interface {intf} ofport_request={port}'
            )

        cmd = 'ovs-vsctl ' + ' '.join(parts)
        output = switch.cmd(cmd)

        if 'ovs-vsctl:' in output:
            raise RuntimeError(
                f"Błąd przy dodawaniu portów do {switch} "
                f"(paczka od {start_idx}): {output.strip()}"
            )


def start_network_batched(net, batch_size=25):
    """Odpowiednik net.start(), ale switche OVS startują z portami
    dodawanymi w paczkach."""

    if not net.built:
        net.build()

    info('*** Starting controller\n')
    for controller in net.controllers:
        info(controller.name + ' ')
        controller.start()
    info('\n')

    info(f'*** Starting {len(net.switches)} switches\n')
    for switch in net.switches:
        info(switch.name + ' ')
        start_ovs_switch_batched(switch, net.controllers, batch_size=batch_size)
    info('\n')

    if net.waitConn:
        net.waitConnected()
# Warianty transmisji snapshotów (porównywane na tych samych parametrach sieci)
VARIANTS = {
    "A":  {"snap_transport": "tcp",     "cc": "",         "fec_k": 0},  # TCP, wspólne połączenie ze zleceniami
    "A2": {"snap_transport": "tcp_sep", "cc": "",         "fec_k": 0},  # TCP, osobne połączenie (bez HOL)
    "B":  {"snap_transport": "rudp",    "cc": "fixed:16", "fec_k": 0},  # RUDP, stałe okno
    "C":  {"snap_transport": "rudp",    "cc": "aimd:4",   "fec_k": 0},  # RUDP, AIMD stratowe
    "C2": {"snap_transport": "rudp",    "cc": "daimd:4",  "fec_k": 0},  # RUDP, AIMD opóźnieniowe
    "D":  {"snap_transport": "rudp",    "cc": "daimd:4",  "fec_k": 8},  # C2 + FEC XOR
}


# Ataki (część bezpieczeństwa): skrypty z attacks/ uruchamiane na hoście hA od --attack-start.
# Wpis: lista (skrypt, argumenty); mirror=True -> przełącznik kopiuje cały ruch na port hA (podsłuch).
# sniff.py startuje razem z siecią (pasywny obserwator musi widzieć logowanie), pozostałe od --attack-start.
EARLY_SCRIPTS = {"sniff.py"}
ATTACKER_IP = "10.0.0.240/24"
ATTACKS = {
    "none": {"procs": [], "mirror": False},
    "sniff": {"procs": [("sniff.py", ["--iface", "hA-eth1"])], "mirror": True},
    "forge_out": {"procs": [("feed_forge.py", ["--mode", "outsider"])], "mirror": False},
    "forge_in": {"procs": [("feed_forge.py", ["--mode", "insider"])], "mirror": False},
    # łańcuch: podsłuch zdobywa klucz HMAC wysłany bez TLS, fałszerz go używa
    "forge_sniffed": {"procs": [("sniff.py", ["--iface", "hA-eth1"]),
                                ("feed_forge.py", ["--mode", "sniffed"])], "mirror": True},
    # S3: ataki na RUDP
    "ack_spoof": {"procs": [("ack_spoof.py", ["--iface", "hA-eth1"])], "mirror": True},
    # złośliwy klient: zwykły bot z STONX_CLIENT_OPTACK, ciągle pobiera duże snapshoty przez RUDP
    "optack": {"procs": [("../client.py", ["--order-freq", "0", "--snap-freq", "0.5", "--client-id", "hA",
                                           "--metrics-file", "{run_dir}/hA_events.csv",
                                           "--snap-transport", "rudp"])],
               "mirror": False, "env": {"STONX_CLIENT_OPTACK": "64"}},
    # S4: dostępność
    "flood": {"procs": [("flood.py", ["--mode", "orders", "--conns", "4", "--rate", "0"])], "mirror": False},
    "multiconn": {"procs": [("flood.py", ["--mode", "orders", "--conns", "100", "--rate", "40"])],
                  "mirror": False},
    "bruteforce": {"procs": [("flood.py", ["--mode", "bruteforce", "--conns", "20", "--crack-at", "1000"])], "mirror": False},
}


def setup_mirror(switch, attacker_port, exclude=()):
    """OVS: kopia ruchu wchodzącego na każdy port przełącznika -> port napastnika (SPAN).
    Port wyjściowy mirrora OVS tylko nadaje - ruch, który na niego wchodzi, jest odrzucany. Dlatego napastnik
    ma dwa interfejsy: hA-eth0 (zwykły, do nadawania) i hA-eth1 (tylko odbiór kopii ruchu)."""
    ports = [intf.name for intf in switch.intfList() if intf.name not in ("lo", attacker_port, *exclude)
             and intf.name.startswith(switch.name + "-")]
    ids = " ".join(f"-- --id=@p{i} get Port {p}" for i, p in enumerate(ports))
    src = ",".join(f"@p{i}" for i in range(len(ports)))
    switch.cmd(f"ovs-vsctl -- --id=@out get Port {attacker_port} {ids} "
               f"-- --id=@m create Mirror name=spy select_src_port={src} output-port=@out "
               f"-- set Bridge {switch.name} mirrors=@m")


def resolve_variants(args):
    """Zwraca (lista konfiguracji per klient, wspólne cc i fec_k serwera RUDP)."""
    names = args.mix.split(",") if args.mix else [args.variant]
    per_client = []
    for name in names:
        v = dict(VARIANTS[name], variant=name)
        if v["snap_transport"] == "rudp":
            if args.cc:
                v["cc"] = args.cc
            if args.fec_k is not None:
                v["fec_k"] = args.fec_k
        per_client.append(v)
    rudp = {(v["cc"], v["fec_k"]) for v in per_client if v["snap_transport"] == "rudp"}
    if len(rudp) > 1:
        raise SystemExit(f"--mix: serwer obsługuje jedną konfigurację RUDP naraz, a jest {rudp}")
    cc, fec_k = rudp.pop() if rudp else ("", 0)
    return per_client, cc, fec_k


def parse_args():
    parser = argparse.ArgumentParser(description="Skrypt pojedynczego eksperymentu sieciowego")

    # Parametry eksperymentu
    parser.add_argument("--num-clients", type=int, default=10, help="Liczba klientów biorących udział w teście")
    parser.add_argument("--bw", type=int, default=10, help="Przepustowość sieci (Mbps)")
    parser.add_argument("--delay", type=str, default="0ms", help="Opóźnienie w sieci (np. '0ms', '50ms')")
    parser.add_argument("--loss", type=float, default=0.0, help="Procentowa utrata pakietów")
    parser.add_argument("--order_freq", type=float, default=0.1, help="Częstotliwosć zleceń")
    parser.add_argument("--snap_freq", type=float, default=5.0, help="Częstotliwość snapshotów")
    parser.add_argument("--repetition", type=int, default=1, help="Numer powtórzenia tego samego zestawu parametrów")

    # Snapshoty / RUDP
    parser.add_argument("--variant", choices=sorted(VARIANTS), default="A",
                        help="Wariant transmisji snapshotów (A, A2, B, C, C2, D)")
    parser.add_argument("--mix", type=str, default="",
                        help="Warianty klientów na zmianę, np. 'A,C2' (eksperyment współistnienia)")
    parser.add_argument("--cc", type=str, default="", help="Nadpisanie sterowania RUDP, np. fixed:64")
    parser.add_argument("--fec-k", type=int, default=None, help="Nadpisanie K dla FEC (0 = wył.)")
    parser.add_argument("--queue", type=int, default=100, help="max_queue_size łączy (pakiety)")
    parser.add_argument("--snap-limit", type=int, default=10000,
                        help="Ticki w snapshocie (20 B/tick): 1000~20KB, 10000~200KB, 50000~1MB")
    parser.add_argument("--duration", type=float, default=TEST_DURATION, help="Czas testu (s)")

    # Bezpieczeństwo
    parser.add_argument("--attack", choices=sorted(ATTACKS), default="none", help="Scenariusz ataku z hosta hA")
    parser.add_argument("--attack-start", type=float, default=10.0, help="Start ataku po N s testu")
    parser.add_argument("--tls", action="store_true", help="TLS 1.3 na połączeniach TCP")
    parser.add_argument("--pw-hash", action="store_true", help="Hasła na serwerze jako scrypt")
    parser.add_argument("--feed-auth", choices=["none", "hmac", "ed25519"], default="none",
                        help="Uwierzytelnianie feedu multicast")
    parser.add_argument("--feed-fec", type=str, default="none",
                        help="FEC strumienia cen: none | rep:R (tick + R poprzednich) | xor:K (parzystość co K)")
    parser.add_argument("--no-feed-nack", action="store_true",
                        help="Klienci nie uzupełniają luk w feedzie (wariant odniesienia serii F)")
    parser.add_argument("--rudp-auth", action="store_true", help="RUDP: nonce w chunkach + ACK z HMAC")
    parser.add_argument("--rate-limit", action="store_true", help="Token bucket: zlecenia i nieudane logowania")
    parser.add_argument("--detect", action="store_true", help="Detektor anomalii (CUSUM) z banem IP")
    # linie odniesienia dla bufferbloat (seria E8)
    parser.add_argument("--aqm", choices=["none", "fq_codel"], default="none",
                        help="AQM na wyjściu serwera (wąskie gardło snapshotów); fq_codel wymaga loss=0")
    parser.add_argument("--tcp-cc", type=str, default="",
                        help="Sterowanie przeciążeniem TCP na wszystkich hostach, np. bbr, cubic (domyślnie jądra)")


    # Parametry zapisu
    parser.add_argument("--output-dir", type=str, default=RESULTS_DIR,
                        help="Ścieżka do folderu, w którym zapisane zostaną wyniki")

    return parser.parse_args()

def setup_aqm(host, intf, bw_mbit, limit, kind):
    """Zastępuje kolejkę TCLink (htb + netem z limitem) na wyjściu hosta przez htb + fq_codel.

    htb ogranicza przepływność jak w TCLink, więc kolejka tworzy się w liściu fq_codel: osobna kolejka na
    przepływ (zlecenia nie stoją za snapshotami innego połączenia) i CoDel (odrzuca, gdy pakiet czeka > 5 ms).
    """
    cmds = [
        f"tc qdisc del dev {intf} root",
        f"tc qdisc add dev {intf} root handle 5: htb default 1",
        f"tc class add dev {intf} parent 5: classid 5:1 htb rate {bw_mbit}mbit",
        f"tc qdisc add dev {intf} parent 5:1 handle 10: {kind} limit {limit}",
    ]
    for c in cmds:
        out = host.cmd(c + " 2>&1").strip()
        if out and not c.startswith("tc qdisc del"):
            raise SystemExit(f"--aqm: '{c}' -> {out}")
    info(host.cmd(f"tc qdisc show dev {intf}"))


def setup_tcp_cc(hosts, cc):
    """Ustawia sterowanie przeciążeniem TCP w przestrzeni nazw każdego hosta (sysctl jest per netns)."""
    os.system(f"modprobe tcp_{cc} 2>/dev/null")
    for h in hosts:
        h.cmd(f"sysctl -w net.ipv4.tcp_congestion_control={cc}")
        got = h.cmd("sysctl -n net.ipv4.tcp_congestion_control").strip()
        if got != cc:
            raise SystemExit(f"--tcp-cc {cc}: host {h.name} ma '{got}' "
                             f"(dostępne: {h.cmd('sysctl -n net.ipv4.tcp_available_congestion_control').strip()})")


def half_delay(delay):
    if delay.endswith("ms"):
        delay = delay[:-2]
    value = float(delay)
    return f"{value / 2:g}ms"

def delay_to_ms(delay):
    """Konwertuje string opóźnienia ('0ms', '50ms', '10ms') na float w ms."""
    if delay is None:
        return None
    d = str(delay).strip()
    if d.endswith("ms"):
        d = d[:-2]
    elif d.endswith("s"):
        d = str(float(d[:-1]) * 1000)
    try:
        return float(d)
    except ValueError:
        return None

def percentile(values, p):
    """Percentyl bez dodatkowych zależności."""
    if not values:
        return None

    values = sorted(float(v) for v in values)

    if len(values) == 1:
        return values[0]

    rank = (len(values) - 1) * (p / 100.0)
    lo = math.floor(rank)
    hi = math.ceil(rank)

    if lo == hi:
        return values[lo]

    return values[lo] + (values[hi] - values[lo]) * (rank - lo)


def safe_mean(values):
    return statistics.fmean(values) if values else None


def safe_max(values):
    return max(values) if values else None


def safe_min(values):
    return min(values) if values else None


def terminate_process(process, name, timeout=1.0):
    """Kontrolowane zakończenie procesu Mininet + fallback na SIGKILL."""
    if process is None:
        return

    try:
        if process.poll() is not None:
            return
    except Exception:
        pass

    info(f"*** Zatrzymywanie procesu: {name}\n")

    try:
        process.terminate()
    except Exception:
        try:
            os.kill(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except Exception:
            pass

    try:
        process.wait(timeout=timeout)
        return
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass

    info(f"*** {name} nie zakończył się po SIGTERM -> SIGKILL\n")

    try:
        process.kill()
    except Exception:
        try:
            os.kill(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except Exception:
            pass

    try:
        process.wait(timeout=1)
    except Exception:
        pass


def setup_multicast(host):
    """Włącza multicast i dodaje trasę multicastową na hoście Mininet."""
    intf = host.defaultIntf().name

    host.cmd(f"ip link set {intf} multicast on")

    # Nie przerywamy testu, jeżeli trasa już istnieje.
    host.cmd(
        f"ip route replace {MULTICAST_CIDR} dev {intf}"
    )


def read_interface_stats(host):
    """Czyta statystyki interfejsu hosta jednym wywołaniem cat."""
    intf = host.defaultIntf().name

    paths = [
        f"/sys/class/net/{intf}/statistics/rx_bytes",
        f"/sys/class/net/{intf}/statistics/tx_bytes",
        f"/sys/class/net/{intf}/statistics/rx_packets",
        f"/sys/class/net/{intf}/statistics/tx_packets",
    ]

    result = host.cmd("cat " + " ".join(paths)).strip().split()

    if len(result) != 4:
        return {
            "rx_bytes": 0,
            "tx_bytes": 0,
            "rx_packets": 0,
            "tx_packets": 0,
        }

    return {
        "rx_bytes": int(result[0]),
        "tx_bytes": int(result[1]),
        "rx_packets": int(result[2]),
        "tx_packets": int(result[3]),
    }


# ============================================================
# MONITOR ZASOBÓW / SIECI
# ============================================================


class ResourceMonitor:
    def __init__(self, server, clients, output_file):
        self.server = server
        self.clients = clients
        self.output_file = output_file

        self.processes = {}
        self.initial_network = {}
        self.samples = []

        # psutil wymaga pierwszego cpu_percent() jako punktu odniesienia.
        self._register_process("server", None)

        for client in clients:
            self._register_process(client.name, None)

        for host in [server] + clients:
            self.initial_network[host.name] = read_interface_stats(host)

        self.file = open(
            output_file,
            "w",
            newline="",
            encoding="utf-8",
        )

        self.writer = csv.writer(self.file, delimiter=";")
        self.writer.writerow([
            "time_s",
            "host",
            "role",
            "pid",
            "process_alive",
            "cpu_percent",
            "rss_bytes",
            "rx_bytes",
            "tx_bytes",
            "rx_packets",
            "tx_packets",
        ])
        self.file.flush()

    def _register_process(self, name, process):
        self.processes[name] = {
            "process": process,
            "psutil": None,
            "role": "server" if name == "server" else "client",
        }

    def attach_process(self, name, process):
        entry = self.processes[name]
        entry["process"] = process

        try:
            p = psutil.Process(process.pid)
            p.cpu_percent(interval=None)
            entry["psutil"] = p
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            entry["psutil"] = None

    def sample(self, elapsed_s, hosts_by_name):
        for name, entry in self.processes.items():
            host = hosts_by_name[name]
            process = entry["process"]
            p = entry["psutil"]

            cpu = None
            rss = None
            alive = False
            pid = ""

            if process is not None:
                pid = process.pid

            if p is not None:
                try:
                    alive = p.is_running()
                    if alive:
                        cpu = p.cpu_percent(interval=None)
                        rss = p.memory_info().rss
                except (
                    psutil.NoSuchProcess,
                    psutil.AccessDenied,
                    psutil.ZombieProcess,
                ):
                    alive = False

            stats = read_interface_stats(host)

            row = {
                "time_s": elapsed_s,
                "host": name,
                "role": entry["role"],
                "pid": pid,
                "process_alive": alive,
                "cpu_percent": cpu,
                "rss_bytes": rss,
                **stats,
            }

            self.samples.append(row)

            self.writer.writerow([
                row["time_s"],
                row["host"],
                row["role"],
                row["pid"],
                row["process_alive"],
                row["cpu_percent"],
                row["rss_bytes"],
                row["rx_bytes"],
                row["tx_bytes"],
                row["rx_packets"],
                row["tx_packets"],
            ])

        self.file.flush()

    def close(self):
        self.file.flush()
        self.file.close()

    def resource_summary(self):
        summary = {}

        for name in self.processes:
            rows = [r for r in self.samples if r["host"] == name]

            cpu_values = [
                r["cpu_percent"]
                for r in rows
                if r["cpu_percent"] is not None
            ]

            rss_values = [
                r["rss_bytes"]
                for r in rows
                if r["rss_bytes"] is not None
            ]

            if rows:
                last = rows[-1]
                first = rows[0]

                summary[name] = {
                    "cpu_avg_percent": safe_mean(cpu_values),
                    "cpu_max_percent": safe_max(cpu_values),
                    "ram_avg_bytes": safe_mean(rss_values),
                    "ram_max_bytes": safe_max(rss_values),
                    "rx_bytes_delta": max(
                        0,
                        last["rx_bytes"] - first["rx_bytes"]
                    ),
                    "tx_bytes_delta": max(
                        0,
                        last["tx_bytes"] - first["tx_bytes"]
                    ),
                    "rx_packets_delta": max(
                        0,
                        last["rx_packets"] - first["rx_packets"]
                    ),
                    "tx_packets_delta": max(
                        0,
                        last["tx_packets"] - first["tx_packets"]
                    ),
                }
            else:
                summary[name] = {}

        # Dodatkowo podajemy agregat klientów.
        client_names = [c.name for c in self.clients]
        client_data = [summary[n] for n in client_names]

        client_cpu_avg = [
            x["cpu_avg_percent"]
            for x in client_data
            if x.get("cpu_avg_percent") is not None
        ]

        client_cpu_max = [
            x["cpu_max_percent"]
            for x in client_data
            if x.get("cpu_max_percent") is not None
        ]

        client_ram_avg = [
            x["ram_avg_bytes"]
            for x in client_data
            if x.get("ram_avg_bytes") is not None
        ]

        client_ram_max = [
            x["ram_max_bytes"]
            for x in client_data
            if x.get("ram_max_bytes") is not None
        ]

        summary["aggregate_clients"] = {
            "cpu_avg_percent_per_client": safe_mean(client_cpu_avg),
            "cpu_max_percent_any_client": safe_max(client_cpu_max),
            "ram_avg_bytes_per_client": safe_mean(client_ram_avg),
            "ram_max_bytes_any_client": safe_max(client_ram_max),
            "rx_bytes_delta_total": sum(
                x.get("rx_bytes_delta", 0) for x in client_data
            ),
            "tx_bytes_delta_total": sum(
                x.get("tx_bytes_delta", 0) for x in client_data
            ),
            "rx_packets_delta_total": sum(
                x.get("rx_packets_delta", 0) for x in client_data
            ),
            "tx_packets_delta_total": sum(
                x.get("tx_packets_delta", 0) for x in client_data
            ),
        }

        return summary

def get_environment_info():
    try:
        cpu_count = os.cpu_count()
    except Exception:
        cpu_count = None

    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_kb = int(line.split()[1])
                    break
            else:
                mem_kb = None
    except Exception:
        mem_kb = None

    return {
        "cpu_count": cpu_count,
        "mem_total_kb": mem_kb,
    }
# ============================================================
# ODCZYT EVENTÓW KLIENTÓW
# ============================================================


def read_client_events(run_dir, clients):
    """Czyta *_events.csv i zwraca zdarzenia oraz statystyki wiadomości."""
    events = []

    for client in clients:
        path = run_dir / f"{client.name}_events.csv"

        if not path.exists():
            continue

        with open(path, "r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter=";")

            for row in reader:
                row["_source_file"] = path.name
                row["_client"] = client.name
                events.append(row)

    return events


def build_message_summary(events, run_dir):
    """Tworzy statystyki per typ wiadomości."""
    by_type = defaultdict(lambda: {
        "events": 0,
        "sent": 0,
        "received": 0,
        "timeouts": 0,
        "bytes": [],
        "rtts": [],
        "lost_packets": 0,
    })

    for row in events:
        msg_type = row.get("message_type") or "unknown"
        item = by_type[msg_type]

        item["events"] += 1

        event = row.get("event", "")

        if event == "send":
            item["sent"] += 1
        elif event == "receive":
            item["received"] += 1
        elif event == "timeout":
            item["timeouts"] += 1

        try:
            b = int(row.get("bytes") or 0)
            if b > 0:
                item["bytes"].append(b)
        except (ValueError, TypeError):
            pass

        try:
            rtt = float(row.get("rtt_ms") or "")
            item["rtts"].append(rtt)
        except (ValueError, TypeError):
            pass

        try:
            item["lost_packets"] += int(
                row.get("lost_packets") or 0
            )
        except (ValueError, TypeError):
            pass

    output = []

    for msg_type in sorted(by_type):
        item = by_type[msg_type]
        sizes = item["bytes"]
        rtts = item["rtts"]

        output.append({
            "message_type": msg_type,
            "events": item["events"],
            "sent": item["sent"],
            "received": item["received"],
            "timeouts": item["timeouts"],
            "lost_packets": item["lost_packets"],
            "size_min_bytes": safe_min(sizes),
            "size_mean_bytes": safe_mean(sizes),
            "size_max_bytes": safe_max(sizes),
            "rtt_mean_ms": safe_mean(rtts),
            "rtt_p50_ms": percentile(rtts, 50),
            "rtt_p95_ms": percentile(rtts, 95),
            "rtt_p99_ms": percentile(rtts, 99),
            "rtt_max_ms": safe_max(rtts),
        })

    output_path = run_dir / "message_summary.csv"

    with open(
        output_path,
        "w",
        newline="",
        encoding="utf-8",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "message_type",
                "events",
                "sent",
                "received",
                "timeouts",
                "lost_packets",
                "size_min_bytes",
                "size_mean_bytes",
                "size_max_bytes",
                "rtt_mean_ms",
                "rtt_p50_ms",
                "rtt_p95_ms",
                "rtt_p99_ms",
                "rtt_max_ms",
            ],
            delimiter=";",
        )

        writer.writeheader()
        writer.writerows(output)

    return output


def calculate_client_summary(events, test_duration):
    sent = 0
    received = 0
    timeouts = 0
    lost_packets = 0
    duplicates = 0
    rtts = []
    app_tx_bytes = 0
    app_rx_bytes = 0

    per_client = defaultdict(lambda: {
        "sent": 0,
        "received": 0,
        "timeouts": 0,
        "lost_packets": 0,
        "duplicates": 0,
        "rtts": [],
        "tx_bytes": 0,
        "rx_bytes": 0,
    })

    for row in events:
        client = row.get("_client", "unknown")
        item = per_client[client]
        event = row.get("event", "")

        if event == "send":
            sent += 1
            item["sent"] += 1

            try:
                app_tx_bytes += int(row.get("bytes") or 0)
                item["tx_bytes"] += int(row.get("bytes") or 0)
            except (ValueError, TypeError):
                pass

        elif event == "receive":
            received += 1
            item["received"] += 1

            try:
                app_rx_bytes += int(row.get("bytes") or 0)
                item["rx_bytes"] += int(row.get("bytes") or 0)
            except (ValueError, TypeError):
                pass

        elif event == "timeout":
            timeouts += 1
            item["timeouts"] += 1

        elif event == "feed_gap_detected":
            try:
                lost = int(row.get("lost_packets") or 0)
            except (ValueError, TypeError):
                lost = 0

            lost_packets += lost
            item["lost_packets"] += lost

        elif event == "price_reorder_or_duplicate":
            duplicates += 1
            item["duplicates"] += 1

        try:
            rtt = float(row.get("rtt_ms") or "")
            rtts.append(rtt)
            item["rtts"].append(rtt)
        except (ValueError, TypeError):
            pass

    duration = max(float(test_duration), 1e-9)

    result = {
        "messages_sent": sent,
        "messages_received": received,
        "timeouts": timeouts,
        "feed_lost_messages": lost_packets,
        "feed_duplicates_or_reorders": duplicates,
        "rtt_count": len(rtts),
        "rtt_mean_ms": safe_mean(rtts),
        "rtt_p50_ms": percentile(rtts, 50),
        "rtt_p95_ms": percentile(rtts, 95),
        "rtt_p99_ms": percentile(rtts, 99),
        "rtt_max_ms": safe_max(rtts),
        "app_tx_bytes": app_tx_bytes,
        "app_rx_bytes": app_rx_bytes,
        "app_tx_bytes_per_s": app_tx_bytes / duration,
        "app_rx_bytes_per_s": app_rx_bytes / duration,
        "messages_sent_per_s": sent / duration,
        "messages_received_per_s": received / duration,
        "per_client": {},
    }

    for client, item in sorted(per_client.items()):
        result["per_client"][client] = {
            "messages_sent": item["sent"],
            "messages_received": item["received"],
            "timeouts": item["timeouts"],
            "feed_lost_messages": item["lost_packets"],
            "feed_duplicates_or_reorders": item["duplicates"],
            "rtt_mean_ms": safe_mean(item["rtts"]),
            "rtt_p95_ms": percentile(item["rtts"], 95),
            "rtt_p99_ms": percentile(item["rtts"], 99),
            "tx_bytes": item["tx_bytes"],
            "rx_bytes": item["rx_bytes"],
        }

    return result


# ============================================================
# ZBIORCZY METRICS.CSV
# ============================================================


def write_metrics_csv(run_dir, config, client_summary, resource_summary, message_summary, interrupted=False,
                      extra=None):
    """Jedna płaska linia = jeden kompletny eksperyment."""

    server = resource_summary.get("server", {})
    clients = resource_summary.get("aggregate_clients", {})

    row = {
        "run_id": run_dir.name,
        "interrupted": interrupted,
        "repetition": config.get("repetition", 1),
        "num_clients": config["num_clients"],
        "order_freq_s": config["client_params"]["order_freq"],
        "snap_freq_s": config["client_params"]["snap_freq"],
        "bw_mbps": config["network"]["bw"],
        "delay": config["network"]["delay"],
        "delay_ms": delay_to_ms(config["network"]["delay"]),
        "loss_percent": config["network"]["loss"],
        **config.get("snapshot", {}),
        "test_duration_s": config["test_duration"],
        **{
            k: v
            for k, v in client_summary.items()
            if k != "per_client"
        },
        "server_cpu_avg_percent": server.get("cpu_avg_percent"),
        "server_cpu_max_percent": server.get("cpu_max_percent"),
        "server_ram_avg_bytes": server.get("ram_avg_bytes"),
        "server_ram_max_bytes": server.get("ram_max_bytes"),
        "server_rx_bytes": server.get("rx_bytes_delta"),
        "server_tx_bytes": server.get("tx_bytes_delta"),
        "server_rx_packets": server.get("rx_packets_delta"),
        "server_tx_packets": server.get("tx_packets_delta"),
        "clients_cpu_avg_percent": clients.get("cpu_avg_percent_per_client"),
        "clients_cpu_max_percent": clients.get("cpu_max_percent_any_client"),
        "clients_ram_avg_bytes": clients.get("ram_avg_bytes_per_client"),
        "clients_ram_max_bytes": clients.get("ram_max_bytes_any_client"),
        "clients_rx_bytes_total": clients.get("rx_bytes_delta_total"),
        "clients_tx_bytes_total": clients.get("tx_bytes_delta_total"),
        "clients_rx_packets_total": clients.get("rx_packets_delta_total"),
        "clients_tx_packets_total": clients.get("tx_packets_delta_total"),
        "message_types_measured": len(message_summary),
    }

    # Dodatkowo wybrane statystyki konkretnych typów komunikatów.
    by_type = {
        item["message_type"]: item
        for item in message_summary
    }

    for msg_type in [
        "order_req",
        "order_resp",
        "snapshot_req",
        "snapshot_resp",
        "price_update",
    ]:
        item = by_type.get(msg_type, {})
        prefix = msg_type

        row[f"{prefix}_count"] = item.get("events")
        row[f"{prefix}_size_mean_bytes"] = item.get("size_mean_bytes")
        row[f"{prefix}_size_max_bytes"] = item.get("size_max_bytes")
        row[f"{prefix}_rtt_mean_ms"] = item.get("rtt_mean_ms")
        row[f"{prefix}_rtt_p95_ms"] = item.get("rtt_p95_ms")
        row[f"{prefix}_rtt_p99_ms"] = item.get("rtt_p99_ms")

    # Snapshoty / RUDP / TCP: RTT per typ, czasy transferu, narzut, cwnd (rudp_metrics.py)
    row.update(extra or {})

    output_path = run_dir / "metrics.csv"

    with open(
        output_path,
        "w",
        newline="",
        encoding="utf-8",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=list(row.keys()),
            delimiter=";",
        )
        writer.writeheader()
        writer.writerow(row)

    return row


# ============================================================
# MAIN
# ============================================================


def main():
    cleanup()

    args = parse_args()

    NUM_CLIENTS = args.num_clients

    CLIENT_PARAMS = {
        "order_freq": args.order_freq,
        "snap_freq": args.snap_freq,
    }

    NETWORK = {
        "bw": args.bw,  # Mbps
        "delay": args.delay,
        "loss": args.loss,  # %
    }

    global TEST_DURATION
    TEST_DURATION = args.duration
    QUEUE = args.queue
    PER_CLIENT, RUDP_CC, RUDP_FEC_K = resolve_variants(args)
    SNAPSHOT = {
        "variant": args.mix.replace(",", "+") if args.mix else args.variant,
        "snap_transport": "+".join(sorted({v["snap_transport"] for v in PER_CLIENT})),
        "cc": RUDP_CC,
        "fec_k": RUDP_FEC_K,
        "queue_pkts": QUEUE,
        "snap_limit": args.snap_limit,
        # bezpieczeństwo
        "attack": args.attack,
        "attack_start_s": args.attack_start if args.attack != "none" else "",
        "tls": int(args.tls),
        "pw_hash": int(args.pw_hash),
        "feed_auth": args.feed_auth,
        "rudp_auth": int(args.rudp_auth),
        "feed_fec": args.feed_fec,
        "feed_nack": int(not args.no_feed_nack),
        "rate_limit": int(args.rate_limit),
        "detect": int(args.detect),
        "aqm": args.aqm,
        "tcp_cc": args.tcp_cc or "default",
    }
    if args.aqm != "none" and args.loss:
        raise SystemExit("--aqm: łącze serwera nie ma netem, więc straty byłyby tylko na łączach klientów; użyj --loss 0")

    if hasattr(args, 'output_dir') and args.output_dir:
        run_dir = Path(args.output_dir)
        run_id = run_dir.name  # Jako run_id posłuży nazwa folderu (np. "run_1")
    else:
        run_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        # Zakładam, że RESULTS_DIR jest zdefiniowane wyżej jako obiekt Path
        run_dir = RESULTS_DIR / run_id

    run_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    run_dir = run_dir.resolve()
    # --- KONIEC ZMIAN ---

    config = {
        "run_id": run_id,
        "repetition": args.repetition,
        "environment": get_environment_info(),
        "num_clients": NUM_CLIENTS,
        "server_ip": SERVER_IP,
        "client_script": str(CLIENT_SCRIPT),
        "server_script": str(SERVER_SCRIPT),
        "python": VENV_PYTHON,
        "client_params": CLIENT_PARAMS,
        "network": NETWORK,
        "snapshot": SNAPSHOT,
        "test_duration": TEST_DURATION,
        "resource_sample_interval": RESOURCE_SAMPLE_INTERVAL,
        "client_request_timeout": CLIENT_REQUEST_TIMEOUT,
        "multicast_cidr": MULTICAST_CIDR,
    }

    with open(
        run_dir / "config.json",
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(config, f, indent=4)

    # Środowisko procesów klient/serwer.
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["LANG"] = "C.UTF-8"
    env["LC_ALL"] = "C.UTF-8"
    env["PYTHONUNBUFFERED"] = "1"
    # Serwer zapisuje swoje zdarzenia do katalogu bieżącego eksperymentu.
    env["STONX_RUN_DIR"] = str(run_dir)
    env["STONX_CC"] = RUDP_CC or "aimd:4"
    env["STONX_FEC_K"] = str(RUDP_FEC_K)
    env["STONX_SNAP_LIMIT"] = str(args.snap_limit)
    env["STONX_HISTORY_FILE"] = str(BASE_DIR / "output.json")   # gen_history.py
    env["STONX_TLS"] = "1" if args.tls else "0"
    env["STONX_PW_HASH"] = "1" if args.pw_hash else "0"
    env["STONX_FEED_AUTH"] = args.feed_auth
    env["STONX_RUDP_AUTH"] = "1" if args.rudp_auth else "0"
    env["STONX_FEED_FEC"] = args.feed_fec
    env["STONX_FEED_NACK"] = "0" if args.no_feed_nack else "1"
    env["STONX_RATE_LIMIT"] = "1" if args.rate_limit else "0"
    env["STONX_DETECT"] = "1" if args.detect else "0"
    env["STONX_CERT_DIR"] = str(BASE_DIR / "certs")
    env["STONX_SERVER_IP"] = SERVER_IP.split("/")[0]
    if args.tls or args.attack != "none":
        import security
        security.gen_certs(BASE_DIR / "certs")   # własne CA + certyfikat serwera (raz)
    attack = ATTACKS[args.attack]
    attack_processes = []
    attack_started = False

    net = None
    server_process = None
    ss_process = None
    tcp_snmp_start = ""
    client_processes = []
    open_logs = []
    monitor = None

    server_log = None
    client_logs = []

    actual_duration = 0.0
    interrupted = False

    try:
        # ----------------------------------------------------
        # MININET
        # ----------------------------------------------------

        net = Mininet(
            controller=None,
            switch=OVSSwitch,
            host=Host,
            link=TCLink,
            autoSetMacs=True,
        )

        server = net.addHost(
            "server",
            ip=SERVER_IP,
        )

        clients = [
            net.addHost(f"h{i}")
            for i in range(1, NUM_CLIENTS + 1)
        ]

        attacker = net.addHost("hA", ip=ATTACKER_IP) if args.attack != "none" else None

        switch = net.addSwitch(
            "s1",
            failMode="standalone",
        )

        info("*** Tworzenie połączeń\n")

        LINK_NETWORK = NETWORK.copy()
        LINK_NETWORK["delay"] = half_delay(NETWORK["delay"])
        SERVER_LINK = LINK_NETWORK
        if args.aqm != "none":
            # całe opóźnienie na łączach klientów (RTT bez zmian = 2 x delay), żeby na wyjściu serwera
            # zamiast netem mogło stać htb + fq_codel (netem z opóźnieniem trzymałby kolejkę u siebie)
            LINK_NETWORK = dict(NETWORK, delay=NETWORK["delay"])
            SERVER_LINK = dict(NETWORK, delay="0ms")

        for client in clients:
            net.addLink(
                client,
                switch,
                cls=TCLink,
                **LINK_NETWORK,
                max_queue_size=QUEUE,
            )

        server_link = net.addLink(
            server,
            switch,
            cls=TCLink,
            **SERVER_LINK,
            max_queue_size=QUEUE,
        )

        if attacker is not None:   # napastnik w tej samej sieci, te same parametry łącza
            attacker_link = net.addLink(attacker, switch, cls=TCLink, **LINK_NETWORK, max_queue_size=QUEUE)
            # drugi interfejs (hA-eth1) tylko na kopię ruchu z mirrora, bez IP i bez emulacji łącza
            spy_link = net.addLink(attacker, switch, cls=TCLink) if attack["mirror"] else None

        # 2. Podpinamy fizyczny interfejs eth1 ZA POMOCĄ MININETA
        # Żadnego "os.system(add-port)"! Klasa Intf zrobi to bezpiecznie pod maską.
        ext_intf = "eth1"
        os.system(f"ip link set {ext_intf} up")


        info("*** Uruchamianie sieci\n")
        start_network_batched(net, batch_size=25)
        Intf(ext_intf, node=switch)

        # 3. Konfigurujemy cały multicast JEDNĄ komendą, bezpośrednio przez obiekt switcha
        info("*** Konfiguracja multicastu s1\n")
        switch.cmd(
            'ovs-vsctl set bridge s1 '
            'mcast_snooping_enable=false '
            'other-config:mcast-snooping-disable-flood-unregistered=false'
        )

        switch.cmd('ovs-vsctl set bridge s1 mcast_snooping_enable=true')

        for host in net.hosts:
            setup_multicast(host)

        server_intf = server_link.intf1.name
        if args.aqm != "none":
            setup_aqm(server, server_intf, NETWORK["bw"], QUEUE, args.aqm)
        if args.tcp_cc:
            setup_tcp_cc(net.hosts, args.tcp_cc)
        with open(run_dir / "tc_qdisc_start.txt", "w") as f:
            f.write(server.cmd(f"tc -s qdisc show dev {server_intf}"))
            f.write(server.cmd("sysctl net.ipv4.tcp_congestion_control"))

        if attacker is not None and attack["mirror"]:
            setup_mirror(switch, spy_link.intf2.name, exclude=(attacker_link.intf2.name,))
            attacker.cmd("ip link set hA-eth1 up promisc on")
        # ----------------------------------------------------
        # DEBUG CLI
        # ----------------------------------------------------

        if OPEN_CLI_BEFORE_TEST:
            info(
                "\n*** Sieć działa. Możesz ją sprawdzić.\n"
            )
            info(
                "*** Po zakończeniu wpisz 'exit', "
                "aby rozpocząć test.\n"
            )
            CLI(net)

        # ----------------------------------------------------
        # MONITOR
        # ----------------------------------------------------

        hosts_by_name = {
            server.name: server,
            **{client.name: client for client in clients},
        }

        monitor = ResourceMonitor(
            server,
            clients,
            run_dir / "system_metrics.csv",
        )

        # ----------------------------------------------------
        # SERWER
        # ----------------------------------------------------

        info("\n*** Uruchamianie serwera\n")

        server_log = open(
            run_dir / "server.log",
            "w",
            encoding="utf-8",
        )
        open_logs.append(server_log)

        server_command = [
            VENV_PYTHON,
            str(SERVER_SCRIPT),
        ]

        def start_attack_proc(script, script_args):
            alog = open(run_dir / f"attack_{Path(script).stem}.log", "w", encoding="utf-8")
            open_logs.append(alog)
            attack_processes.append(attacker.popen(
                [VENV_PYTHON, str((BASE_DIR / "attacks" / script).resolve()),
                 *[a.format(run_dir=run_dir) for a in script_args]],
                stdout=alog, stderr=alog, env={**env, **attack.get("env", {})}))

        if attacker is not None:
            for script, script_args in attack["procs"]:
                if script in EARLY_SCRIPTS:
                    start_attack_proc(script, script_args)
            time.sleep(0.5)

        server_process = server.popen(
            server_command,
            stdout=server_log,
            stderr=server_log,
            env=env,
        )

        monitor.attach_process(
            "server",
            server_process,
        )

        # Ślad TCP po stronie serwera (cwnd/srtt/retrans) co 50 ms + licznik retransmisji jądra
        tcp_snmp_start = server.cmd("cat /proc/net/snmp")
        ss_log = open(run_dir / "tcp_ss_raw.txt", "w", encoding="utf-8")
        open_logs.append(ss_log)
        ss_process = server.popen(
            ["sh", "-c",
             'while :; do echo "T $(date +%s%N)"; '
             "ss -tinH state established '( sport = :5001 )'; sleep 0.05; done"],
            stdout=ss_log,
            stderr=subprocess.DEVNULL,
        )

        time.sleep(2)

        # ----------------------------------------------------
        # KLIENCI
        # ----------------------------------------------------

        client_processes = []
        client_logs = []

        for client in clients:
            info(f"*** Uruchamiam {client.name}\n")

            log_file = open(
                run_dir / f"{client.name}.log",
                "w",
                encoding="utf-8",
            )

            client_logs.append(log_file)
            open_logs.append(log_file)

            metrics_file = run_dir / f"{client.name}_events.csv"

            client_command = [
                VENV_PYTHON,
                str(CLIENT_SCRIPT),
                "--order-freq",
                str(CLIENT_PARAMS["order_freq"]),
                "--snap-freq",
                str(CLIENT_PARAMS["snap_freq"]),
                "--client-id",
                client.name,
                "--metrics-file",
                str(metrics_file),
                "--request-timeout",
                str(CLIENT_REQUEST_TIMEOUT),
                "--snap-transport",
                PER_CLIENT[(int(client.name[1:]) - 1) % len(PER_CLIENT)]["snap_transport"],
            ]

            info(
                f"    {' '.join(client_command)}\n"
            )

            process = client.popen(
                client_command,
                stdout=log_file,
                stderr=log_file,
                env=env,
            )

            client_processes.append(process)

            monitor.attach_process(
                client.name,
                process,
            )

            time.sleep(0.01)

        # ----------------------------------------------------
        # TEST
        # ----------------------------------------------------

        info(
            f"\n*** TEST START: {NUM_CLIENTS} klientów, "
            f"{TEST_DURATION}s\n"
        )

        start_time = time.monotonic()
        next_sample = start_time

        while True:
            now = time.monotonic()
            elapsed = now - start_time

            if elapsed >= TEST_DURATION:
                break

            if attacker is not None and not attack_started and elapsed >= args.attack_start:
                attack_started = True
                info(f"*** ATAK START: {args.attack} (t={elapsed:.1f}s)\n")
                (run_dir / "attack_start.txt").write_text(f"{time.time():.6f}\n")   # granica przed/w trakcie
                for script, script_args in attack["procs"]:
                    if script not in EARLY_SCRIPTS:
                        start_attack_proc(script, script_args)

            if now >= next_sample:
                monitor.sample(
                    elapsed,
                    hosts_by_name,
                )
                next_sample += RESOURCE_SAMPLE_INTERVAL

            # Nie śpimy pełnego interwału, żeby zachować dokładność
            # końca testu.
            sleep_for = min(
                0.05,
                max(0.0, next_sample - time.monotonic()),
                max(0.0, TEST_DURATION - elapsed),
            )

            if sleep_for > 0:
                time.sleep(sleep_for)

        actual_duration = time.monotonic() - start_time

        # Ostatnia próbka zasobów.
        monitor.sample(
            actual_duration,
            hosts_by_name,
        )

        info(
            f"\n*** TEST END ({actual_duration:.3f}s)\n"
        )

    except KeyboardInterrupt:
        interrupted = True
        info("\n*** Test przerwany przez użytkownika\n")

        if 'start_time' in locals():
            actual_duration = time.monotonic() - start_time

            if monitor is not None and net is not None:
                try:
                    monitor.sample(
                        actual_duration,
                        hosts_by_name,
                    )
                except Exception:
                    pass

    finally:
        # ----------------------------------------------------
        # ZATRZYMANIE PROCESÓW
        # ----------------------------------------------------

        for process in attack_processes:   # SIGTERM -> napastnik zapisuje attack_stats.json
            terminate_process(process, "attacker", timeout=3.0)

        for i, process in enumerate(client_processes, start=1):
            terminate_process(
                process,
                f"h{i}",
            )

        try:   # zajętość i straty kolejki na wyjściu serwera (backlog, dropped, dla fq_codel też drop_overlimit/ecn)
            with open(run_dir / "tc_qdisc_end.txt", "w") as f:
                f.write(server.cmd(f"tc -s qdisc show dev {server_intf}"))
        except Exception as e:
            info(f"*** tc -s qdisc: {e}\n")

        try:
            tcp_retrans = (rudp_metrics.tcp_retrans_segs(server.cmd("cat /proc/net/snmp"))
                           - rudp_metrics.tcp_retrans_segs(tcp_snmp_start))
        except Exception:
            tcp_retrans = None
        if ss_process is not None:
            terminate_process(ss_process, "ss")

        terminate_process(
            server_process,
            "server",
        )

        # Procesy zostały zatrzymane -> teraz można bezpiecznie zamknąć logi.
        for log_file in open_logs:
            try:
                log_file.flush()
                log_file.close()
            except Exception:
                pass

        if monitor is not None:
            try:
                monitor.close()
            except Exception:
                pass

        # ----------------------------------------------------
        # ANALIZA DANYCH
        # ----------------------------------------------------

        try:
            events = read_client_events(
                run_dir,
                clients if net is not None else [],
            )
        except Exception:
            events = []

        try:
            client_summary = calculate_client_summary(
                events,
                actual_duration or TEST_DURATION,
            )
        except Exception:
            client_summary = {}

        try:
            message_summary = build_message_summary(
                events,
                run_dir,
            )
        except Exception:
            message_summary = []

        try:
            resources = (
                monitor.resource_summary()
                if monitor is not None
                else {}
            )
        except Exception:
            resources = {}

        # ----------------------------------------------------
        # SUMMARY.JSON
        # ----------------------------------------------------

        summary = {
            "run_id": run_id,
            "interrupted": interrupted,
            "duration_s": actual_duration,
            "configuration": config,
            "messages": client_summary,
            "resources": resources,
            "message_types": message_summary,
        }

        with open(
            run_dir / "summary.json",
            "w",
            encoding="utf-8",
        ) as f:
            json.dump(
                summary,
                f,
                indent=4,
                ensure_ascii=False,
            )

        # ----------------------------------------------------
        # METRICS.CSV
        # ----------------------------------------------------

        try:
            write_metrics_csv(
                run_dir,
                {
                    **config,
                    "test_duration": actual_duration,
                },
                client_summary,
                resources,
                message_summary,
                interrupted=interrupted,
                extra={
                    **rudp_metrics.run_summary(run_dir, events),
                    **security_metrics.run_summary(run_dir, events),
                    **feed_metrics.run_summary(run_dir, events),
                    "server_tcp_retrans_segs": tcp_retrans,
                },
            )
        except Exception as e:
            info(
                f"*** Nie udało się zapisać metrics.csv: {e}\n"
            )

        # ----------------------------------------------------
        # MININET STOP
        # ----------------------------------------------------

        if net is not None:
            try:
                net.stop()
            except Exception:
                pass

        info(
            f"\n*** Wyniki zapisane w:\n"
            f"    {run_dir}\n"
        )
        info("*** Pliki: config.json, summary.json, metrics.csv, ")
        info("system_metrics.csv, message_summary.csv oraz logi/events klientów.\n")


if __name__ == "__main__":
    main()
