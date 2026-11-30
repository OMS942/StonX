import os
import sys
import time
import argparse
import random
import signal
import threading

# Zamiast PySide / Qt - używamy lekkiej agregacji (jeśli potrzebna) i zwykłego Pythona
from candle import TickAggregator, CandleAggregator
from client_net import StonXClient
from client_state import ClientState

# NACK luk w feedzie (STONX_FEED_NACK=0 -> luki nie są uzupełniane; wariant odniesienia serii F)
FEED_NACK = os.environ.get("STONX_FEED_NACK", "1") != "0"


class FastAppCLI:
    def __init__(self, client: StonXClient, client_state: ClientState, args):
        self.client = client
        self.client_state = client_state
        self.args = args

        self.syncing = True
        self.buffered_ticks = []
        self.last_seq = 0
        self.history = {}
        self.delivered_any = False
        self.lock = threading.RLock()

        self.running = True
        self.bot_thread = None

        # Opcjonalne agregatory - włączaj tylko jeśli są niezbędne
        self.enable_candles = False
        if self.enable_candles:
            self.one_sec = TickAggregator(1)
            self.one_min = CandleAggregator(60)
            self.last_len_sec = 0
            self.last_len_min = 0

        # PODPIĘCIE DIRECT CALLBACKS (Zamiast sygnałów Qt)
        # Upewnij się, że StonXClient wywołuje te metody bezpośrednio,
        # np. `if self.on_price: self.on_price(...)`
        self.setup_callbacks()

    def setup_callbacks(self):
        # Podpinamy metody bezpośrednio (lub pod sygnały, jeśli klient jeszcze je ma)
        if hasattr(self.client, "signals") and self.client.signals is not None:
            self.client.signals.price_update.connect(self.handle_price)
            self.client.signals.login_result.connect(self.handle_login)
            self.client.signals.snapshot_req.connect(self.client.get_snapshot)
            self.client.signals.snapshot.connect(self.client_state.handle_snapshot)
            self.client.signals.snapshot.connect(self.handle_snapshot)
            self.client.signals.order_result.connect(
                self.client_state.handle_trade_confirmation
            )

    def start_bot_loop(self):
        """Uruchamia generator zleceń w osobnym, lekkim wątku Pythona."""
        if self.args.order_freq > 0 or self.args.snap_freq > 0:
            self.bot_thread = threading.Thread(target=self._bot_loop, daemon=True)
            self.bot_thread.start()

    def _bot_loop(self):
        last_order_time = time.monotonic()
        last_snap_time = time.monotonic()

        while self.running and self.client.running:
            current_time = time.monotonic()

            # 1. Wysyłanie zleceń wg częstotliwości
            if self.args.order_freq > 0:
                while current_time - last_order_time >= self.args.order_freq:
                    side = random.choice([0, 1])
                    self.client.place_order(side, "StonX", 100)
                    last_order_time += self.args.order_freq

            # 2. Wysyłanie zapytania o snapshot
            if (
                self.args.snap_freq > 0
                and current_time - last_snap_time >= self.args.snap_freq
            ):
                self.syncing = True
                self.client.get_snapshot([])
                last_snap_time = current_time

            # Precyzyjny sleep – nie obciąża CPU, usypia wątek na ułamek sekundy
            sleep_time = min(
                self.args.order_freq if self.args.order_freq > 0 else 0.1,
                0.01  # maksymalnie 10ms usypiania
            )
            time.sleep(max(0.001, sleep_time))

    def stop(self):
        self.running = False

    def do_login(self, login, password):
        self.client.connect_and_login(
            self.client.tcp_ip,
            self.client.tcp_port,
            login,
            password,
        )

    def handle_login(self, success, msg):
        if not success:
            sys.stderr.write(f"[-] Błąd logowania: {msg}\n")

    def handle_price(self, seq, ticker, price, ts):
        if self.syncing:
            self.buffered_ticks.append((seq, ticker, price, ts))
            return

        if seq <= self.last_seq:
            self.client.record_metric(
                event="price_reorder_or_duplicate",
                message_type="price_update",
                sequence=seq,
                detail=f"previous_seq={self.last_seq}",
            )
            return

        if seq != self.last_seq + 1:
            missing = seq - self.last_seq - 1
            self.client.record_metric(
                event="feed_gap_detected",
                message_type="price_update",
                sequence=seq,
                lost_packets=missing,
                detail=f"previous_seq={self.last_seq}",
            )
            if FEED_NACK:
                self.syncing = True
                self.client.get_snapshot(list(range(self.last_seq + 1, seq)))
                self.buffered_ticks.append((seq, ticker, price, ts))
                return
            # bez NACK (STONX_FEED_NACK=0): luka zostaje, aplikacja idzie dalej

        self.last_seq = seq
        self.history[seq] = (ts, price)
        self._delivered(seq, ts, "feed")

        # Liczymy świece tylko jeśli włączone
        if self.enable_candles:
            self.one_sec.on_tick(ts, price)
            if len(self.one_sec.closed) != self.last_len_sec:
                closed_candle = self.one_sec.closed[-1]
                self.one_min.on_candle(closed_candle)
                self.last_len_sec = len(self.one_sec.closed)

    def _delivered(self, seq, ts, via):
        """Tick trafił do aplikacji w kolejności: wiek = teraz - znacznik serwera (wspólny zegar w Mininecie)."""
        self.delivered_any = True
        self.client.record_metric(event="tick_delivered", message_type=via, sequence=seq,
                                  detail=f"{(time.time() - ts) * 1000.0:.1f}")

    def handle_snapshot(self, history, _balance, _stocks):
        for ts, price, seq in history:
            self.history[seq] = (ts, price)

        # pierwszy snapshot: nie mamy jeszcze punktu odniesienia
        if self.last_seq == 0 and self.history:
            self.last_seq = min(self.history) - 1

        # przesuwamy last_seq tylko przez ciągłe seq
        first = self.last_seq == 0 or not self.delivered_any
        while self.last_seq + 1 in self.history:
            self.last_seq += 1
            if not first:   # snapshot po zalogowaniu to historia, nie dostarczenie feedu
                self._delivered(self.last_seq, self.history[self.last_seq][0], "snapshot")

        if self.enable_candles:
            self.one_sec = TickAggregator(1)
            self.last_len_sec = 0
            for seq in sorted(self.history):
                ts, price = self.history[seq]
                self.one_sec.on_tick(ts, price)
                if len(self.one_sec.closed) != self.last_len_sec:
                    self.last_len_sec = len(self.one_sec.closed)

        self.syncing = False
        self.buffered_ticks.sort(key=lambda x: x[0])

        buffered = self.buffered_ticks
        self.buffered_ticks = []

        for seq, ticker, price, ts in buffered:
            if seq > self.last_seq:
                self.handle_price(seq, ticker, price, ts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ultra-Fast StonX CLI Client")
    parser.add_argument("-o", "--order-freq", type=float, default=0.0, help="Częstotliwość zleceń w sek.")
    parser.add_argument("-s", "--snap-freq", type=float, default=0.0, help="Częstotliwość snapshotów w sek.")
    parser.add_argument("--client-id", type=str, default="unknown", help="ID klienta.")
    parser.add_argument("--metrics-file", type=str, default=None, help="Plik CSV z metrykami.")
    parser.add_argument("--request-timeout", type=float, default=5.0, help="Timeout.")
    parser.add_argument("--snap-transport", choices=StonXClient.SNAP_TRANSPORTS, default="rudp",
                        help="Transport snapshotów: tcp (A), tcp_sep (A'), rudp (B/C/C'/D).")

    args = parser.parse_args()

    # Usunięto QCoreApplication!

    client = StonXClient(
        client_id=args.client_id,
        metrics_file=args.metrics_file,
        request_timeout=args.request_timeout,
        snap_transport=args.snap_transport,
    )
    client_state = ClientState()
    app_cli = FastAppCLI(client, client_state, args)

    def shutdown_handler(signum, frame):
        app_cli.stop()
        client.close()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown_handler)
    signal.signal(signal.SIGTERM, shutdown_handler)

    # Autodeteckcja serwera
    client.start_listen_udp()
    #time.sleep(0.5)
    client.start_discovery_loop()

    while client.tcp_ip is None and client.running:
        time.sleep(0.05)

    if not client.running:
        sys.exit(0)

    time.sleep(0.5)

    app_cli.do_login("admin", "admin")
    app_cli.start_bot_loop()

    # Zwykła, lekka pętla oczekiwania Pythona (odciąża procesor)
    try:
        while client.running:
            time.sleep(0.5)
    except KeyboardInterrupt:
        shutdown_handler(None, None)