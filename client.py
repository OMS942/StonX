import sys
import time
from datetime import datetime

import protocol
from candle import TickAggregator, CandleAggregator
from client_net import StonXClient

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget,
    QHBoxLayout, QStackedWidget, QVBoxLayout
)
from PySide6.QtCore import QObject, Signal

import pyqtgraph as pg
from gui.plots import CandlestickChart
from gui.login_widget import LoginWidget
from gui.order_widget import OrderWidget
from gui.positions_gui import PositionsWidget
from client_state import ClientState

# =======================
# SYGNAŁ ŚWIEC
# =======================

class CandleSignal(QObject):
    new_candle = Signal(object)
    live_candle = Signal(object)
    clear_chart = Signal()

candle_signal = CandleSignal()


# =======================
# WIDOK WYKRESU
# =======================

class ChartWidget(QWidget):
    def __init__(self, client, client_state):
        super().__init__()

        main_layout = QVBoxLayout(self)

        # ---------- GÓRA: wykres + ordery ----------
        top_layout = QHBoxLayout()

        self.plot = pg.PlotWidget()
        top_layout.addWidget(self.plot, 4)

        self.orders = OrderWidget(client_state)
        top_layout.addWidget(self.orders, 1)

        main_layout.addLayout(top_layout, 4)

        # ---------- DÓŁ: pozycje ----------
        self.positions = PositionsWidget(client_state, client)
        main_layout.addWidget(self.positions, 1)

        # ---------- Wykres świec ----------
        self.chart = CandlestickChart(self.plot, max_candles=10000)
        candle_signal.new_candle.connect(self.chart.add_candle)
        candle_signal.live_candle.connect(self.chart.update_live_candle)
        candle_signal.clear_chart.connect(self.chart.clear_chart)

        # ---------- GUI → klient ----------
        self.orders.order_requested.connect(client.place_order)



# =======================
# OKNO GŁÓWNE
# =======================

class MainWindow(QMainWindow):
    def __init__(self, client: StonXClient):
        super().__init__()

        self.client = client
        self.client_state = client_state

        # agregatory świec
        self.one_sec = TickAggregator(20)
        self.one_min = CandleAggregator(60)
        self.last_len_sec = 0
        self.last_len_min = 0

        self.syncing = True
        self.buffered_ticks = []
        self.last_seq = 0

        # stack widoków
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.login_widget = LoginWidget()
        self.chart_widget = ChartWidget(self.client, client_state)


        self.stack.addWidget(self.login_widget)
        self.stack.addWidget(self.chart_widget)
        self.stack.setCurrentWidget(self.login_widget)

        # sygnały GUI
        self.login_widget.login_requested.connect(self.do_login)

        # sygnały klienta (JEDYNA droga komunikacji)
        self.client.signals.price_update.connect(self.handle_price)
        self.client.signals.login_result.connect(self.handle_login)
        self.client.signals.snapshot_req.connect(self.client.get_snapshot)
        self.client.signals.snapshot.connect(self.client_state.handle_snapshot)
        self.client.signals.snapshot.connect(self.handle_snapshot)
        self.client.signals.order_result.connect(self.client_state.handle_trade_confirmation)

    # ---------- LOGIN ----------

    def do_login(self, login, password):
        self.client.connect_and_login(
            self.client.tcp_ip,
            self.client.tcp_port,
            login,
            password
        )

    def handle_login(self, success, msg):
        self.login_widget.status.setText(msg)
        if success:
            self.stack.setCurrentWidget(self.chart_widget)

    # ---------- CENY / ŚWIECE ----------

    def handle_price(self, seq, ticker, price, ts):
        if self.syncing:
            self.buffered_ticks.append((seq, ticker, price, ts))
            return

        if self.last_seq != seq - 1:
            self.client.signals.snapshot_req.emit()
            self.syncing = True

        self.last_seq = seq

        self.one_sec.on_tick(ts, price)
        # emit bieżącej świeczki
        if self.one_sec.current:
            candle_signal.live_candle.emit(self.one_sec.current)  # nowy sygnał dla live

        # jeśli zamknięto świeczkę sekundową
        if len(self.one_sec.closed) != self.last_len_sec:
            closed_candle = self.one_sec.closed[-1]
            candle_signal.new_candle.emit(closed_candle)

            self.one_min.on_candle(closed_candle)
            self.last_len_sec = len(self.one_sec.closed)

            if len(self.one_min.closed) != self.last_len_min:
                self.last_len_min = len(self.one_min.closed)

    def handle_snapshot(self, last_seq, history, _balance, _history_positions):
        self.last_seq = last_seq
        candle_signal.clear_chart.emit()
        self.one_sec = TickAggregator(20)
        self.last_len_sec = 0

        for ts, price in history:
            self.one_sec.on_tick(ts, price)
            if len(self.one_sec.closed) != self.last_len_sec:
                closed_candle = self.one_sec.closed[-1]
                candle_signal.new_candle.emit(closed_candle)
                self.last_len_sec = len(self.one_sec.closed)

        self.syncing = False

        self.buffered_ticks.sort(key=lambda x: x[0])

        for seq, ticker, price, ts in self.buffered_ticks:
            if seq > self.last_seq:
                self.handle_price(seq, ticker, price, ts)

# =======================
# STYLE
# =======================

def load_style(app):
    with open("style.qss", "r", encoding="utf-8") as f:
        app.setStyleSheet(f.read())


# =======================
# START APLIKACJI
# =======================

if __name__ == "__main__":
    client = StonXClient()
    client_state = ClientState()
    client.start_listen_udp()
    client.start_discovery_loop()

    while client.tcp_ip is None:
        time.sleep(0.2)

    app = QApplication(sys.argv)
    load_style(app)

    window = MainWindow(client)
    window.show()

    sys.exit(app.exec())
