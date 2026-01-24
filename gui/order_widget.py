from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QLabel
)
from PySide6.QtCore import Signal, Qt

class OrderWidget(QWidget):
    # Signal do wysyłania zlecenia: order_type (0=BUY,1=SELL), ticker, amount
    order_requested = Signal(int, str, float)

    def __init__(self, client_state):
        super().__init__()

        self.state = client_state

        self.state.trade_message.connect(self.show_status)

        self.ticker = QLineEdit("StonX")
        self.amount = QLineEdit("10")

        buy_btn = QPushButton("BUY")
        sell_btn = QPushButton("SELL")

        buy_btn.clicked.connect(lambda: self.emit_order(0))
        sell_btn.clicked.connect(lambda: self.emit_order(1))

        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("color: #ffffff; font-weight: bold; margin-top: 5px;")

        # --- Główny layout ---
        main_layout = QVBoxLayout(self)
        main_layout.setSpacing(3)  # mniejszy spacing
        main_layout.setContentsMargins(5, 5, 5, 5)

        # Ticker
        lbl_ticker = QLabel("Ticker")
        lbl_ticker.setContentsMargins(0, 0, 0, 0)  # usuwa dolny margines
        main_layout.addWidget(lbl_ticker)
        main_layout.addWidget(self.ticker)

        # Ilość
        lbl_amount = QLabel("Ilość")
        lbl_amount.setContentsMargins(0, 0, 0, 0)  # usuwa dolny margines
        main_layout.addWidget(lbl_amount)
        main_layout.addWidget(self.amount)

        # Przyciski obok siebie
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(5)
        btn_layout.addWidget(buy_btn)
        btn_layout.addWidget(sell_btn)
        main_layout.addLayout(btn_layout)

        # Pole statusu
        main_layout.addWidget(self.status_label)

    def emit_order(self, order_type: int):
        """Emitujemy zlecenie do klienta"""
        try:
            amt = float(self.amount.text())
            self.order_requested.emit(order_type, self.ticker.text(), amt)
        except ValueError:
            self.show_status("Błędna ilość", success=False)

    def show_status(self, msg: str, success: bool = True):
        """Aktualizuje pole statusu"""
        color = "#ff5252" if success else "#00e676"
        self.status_label.setStyleSheet(f"color: {color}; font-weight: bold; margin-top: 5px;")
        self.status_label.setText(msg)
