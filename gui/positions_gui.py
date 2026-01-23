from PySide6.QtWidgets import (QWidget, QVBoxLayout, QTableWidget,
                               QTableWidgetItem, QPushButton, QHeaderView, QLabel)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor


class PositionsWidget(QWidget):
    def __init__(self, client_state, client_net):
        super().__init__()

        self.state = client_state  # Dostęp do danych (portfolio)
        self.net = client_net  # Dostęp do sieci (żeby wysłać zlecenie zamknięcia)

        self.row_map = {}  # Szybka mapa: "BTC" -> wiersz 0

        # --- Layout ---
        self.layout = QVBoxLayout(self)

        # Etykieta Salda
        self.lbl_balance = QLabel("Saldo: --- USD")
        self.lbl_balance.setStyleSheet("font-size: 16px; font-weight: bold; color: #00ff00; margin-bottom: 5px;")
        self.layout.addWidget(self.lbl_balance)

        # Tabela
        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["Ticker", "Ilość", "Śr. Cena", "Akt. Cena", "Zysk/Strata", "Akcja"])

        # Rozciąganie kolumn
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)  # Ilość wąska
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)  # Guzik wąski

        self.layout.addWidget(self.table)

        # --- Podłączenie Sygnałów ---
        # 1. Gdy zmieni się portfolio (kupno/sprzedaż) -> przebuduj tabelę
        self.state.portfolio_updated.connect(self.rebuild_table)

        # 2. Gdy zmieni się balans -> zaktualizuj napis
        self.state.balance_updated.connect(self.update_balance_label)

        # 3. Gdy przychodzi tick cenowy (UDP) -> aktualizuj P/L
        # Uwaga: Ten sygnał musi przychodzić z NET (bo tam jest UDP loop)
        self.net.signals.price_update.connect(self.on_price_tick)

    def update_balance_label(self, new_balance):
        self.lbl_balance.setText(f"Saldo: {new_balance:.2f} USD")

    def rebuild_table(self):
        self.table.setRowCount(0)
        """Czyści tabelę i buduje ją od nowa na podstawie ClientState."""
        self.table.setRowCount(0)
        self.row_map.clear()

        portfolio = self.state.portfolio

        for row_idx, (ticker, data) in enumerate(portfolio.items()):
            self.table.insertRow(row_idx)
            self.row_map[ticker] = row_idx  # Zapamiętujemy, w którym wierszu jest dany ticker

            amount = data['amount']
            avg_price = data['avg_price']

            # Wstawianie danych statycznych
            self.table.setItem(row_idx, 0, QTableWidgetItem(ticker))
            self.table.setItem(row_idx, 1, QTableWidgetItem(f"{amount:.4f}"))
            self.table.setItem(row_idx, 2, QTableWidgetItem(f"{avg_price:.2f}"))

            # Placeholdery dla danych dynamicznych
            self.table.setItem(row_idx, 3, QTableWidgetItem("---"))  # Akt. cena
            self.table.setItem(row_idx, 4, QTableWidgetItem("---"))  # P/L

            # Guzik Zamknij Pozycję
            btn_close = QPushButton("X")
            btn_close.setStyleSheet("background-color: #d32f2f; color: white; font-weight: bold;")
            # Lambda, żeby przekazać konkretny ticker i ilość do funkcji
            btn_close.clicked.connect(lambda checked, t=ticker, a=amount: self.close_position(t, a))
            self.table.setCellWidget(row_idx, 5, btn_close)

    def on_price_tick(self, seq, ticker, price, ts):
        """Wywoływane przy KAŻDYM ticku z UDP. Musi być szybkie."""
        # Jeśli nie mamy tego tickera w tabeli, ignorujemy
        if ticker not in self.row_map:
            return

        row = self.row_map[ticker]

        # Pobieramy dane o pozycji ze STANU (nie z tabeli, bo stringi są wolne)
        pos_data = self.state.portfolio.get(ticker)
        if not pos_data: return  # Zabezpieczenie

        avg_price = pos_data['avg_price']
        amount = pos_data['amount']

        # Matematyka
        value_now = price * amount
        cost_basis = avg_price * amount
        pnl = value_now - cost_basis
        pnl_percent = 0.0
        if avg_price > 0:
            pnl_percent = ((price - avg_price) / avg_price) * 100

        # Aktualizacja GUI (tylko 2 komórki)
        item_price = self.table.item(row, 3)
        if not item_price:
            item_price = QTableWidgetItem()
            self.table.setItem(row, 3, item_price)
        item_price.setText(f"{price:.2f}")

        item_pnl = self.table.item(row, 4)
        if not item_pnl:
            item_pnl = QTableWidgetItem()
            self.table.setItem(row, 4, item_pnl)

        item_pnl.setText(f"{pnl:.2f} ({pnl_percent:.1f}%)")

        # Kolorowanie
        if pnl >= 0:
            item_pnl.setForeground(QColor("#00e676"))  # Jasny zielony
        else:
            item_pnl.setForeground(QColor("#ff5252"))  # Czerwony

    def close_position(self, ticker, amount):
        print(f"[GUI] Zamykanie pozycji {ticker}, ilość {amount}")
        # 1 = SELL w Twoim protokole
        # Funkcja send_order musi istnieć w StonXClient
        try:
            # Zakładam, że masz metodę send_order w kliencie sieciowym
            # Jeśli robisz to "na piechotę", wstaw tu pack_order_req i sendall
            self.net.place_order(1, ticker, amount)
        except Exception as e:
            print(f"Błąd wysyłania zlecenia: {e}")