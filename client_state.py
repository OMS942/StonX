# client_state.py
from PySide6.QtCore import QObject, Signal


class ClientState(QObject):
    portfolio_updated = Signal()
    balance_updated = Signal(float)
    trade_message = Signal(str, bool)

    def __init__(self):
        super().__init__()
        self.portfolio = {}  # {'BTC': {'amount': 0.1, 'avg_price': 50000}}
        self.balance = 0.0
        self.orders_history = []

    # --- Metody aktualizujące stan (wywoływane przez sieć) ---

    def handle_snapshot(self, _last_seq, _history, balance, history_positions):
        self.balance = balance
        self.portfolio = {}
        # Zakładamy, że history_positions to lista lub słownik z serwera
        for ticker, data in history_positions.items():
            if data["amount"] == 0:
                continue
            self.portfolio[ticker] = data

        self.balance_updated.emit(self.balance)
        self.portfolio_updated.emit()

    def handle_trade_confirmation(self, status, ticker, avg_price, amount, balance):
        self.balance = balance
        if status == 0:
            self.trade_message.emit("Wykonano zlecenie", status)


            if amount > 0:  # BUY
                self.portfolio[ticker] = {'amount': amount, 'avg_price': avg_price}

            if amount <= 0:  # SELL
                if ticker in self.portfolio:
                    self.portfolio[ticker]['amount'] = -1 * amount
                    if self.portfolio[ticker]['amount'] <= 0:
                        del self.portfolio[ticker]
        else:
            self.trade_message.emit("Nie udało się wykonać zlecenia", status)

        #zrobić obsługe jak sie wysypie
        self.balance_updated.emit(self.balance)
        self.portfolio_updated.emit()
