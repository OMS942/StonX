from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QLabel
)
from PySide6.QtCore import Signal


class OrderWidget(QWidget):
    order_requested = Signal(int, str, float)

    def __init__(self):
        super().__init__()

        self.ticker = QLineEdit("StonX")
        self.amount = QLineEdit("10")

        buy_btn = QPushButton("BUY")
        sell_btn = QPushButton("SELL")

        buy_btn.clicked.connect(lambda: self.emit_order(0))
        sell_btn.clicked.connect(lambda: self.emit_order(1))

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Ticker"))
        layout.addWidget(self.ticker)
        layout.addWidget(QLabel("Ilość"))
        layout.addWidget(self.amount)

        btns = QHBoxLayout()
        btns.addWidget(buy_btn)
        btns.addWidget(sell_btn)

        layout.addLayout(btns)

    def emit_order(self, order_type):
        try:
            amt = float(self.amount.text())
            self.order_requested.emit(order_type, self.ticker.text(), amt)
        except ValueError:
            print("Błędna ilość")
