import threading
import time
import math
import random
import protocol

class ExchangeEngine:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = True
        self.seq = 0
        self.current_price = {"StonX" : 1000.0}
        self.history = []
        self.ticker = ["StonX"]

        self.accounts = {
            "admin": {"nick": "TEST", "password": "admin", "balance": 1000000.0,
                      "stocks": {"StonX": {"amount": 0, "avg_price": self.current_price["StonX"]}}},
            "oliwier": {"nick": "TEST", "password": "oliwier", "balance": 1000000.0,
                      "stocks": {"StonX": {"amount": 500, "avg_price": self.current_price["StonX"]}}},
            "kacper": {"nick": "TEST", "password": "kacper", "balance": 0.0,
                      "stocks": {"StonX": {"amount": 1000, "avg_price": self.current_price["StonX"]}}}
        }

    def update_price(self):
        with self.lock:
            ts = time.time()
            self.history.append((ts, self.current_price["StonX"]))
            self.current_price["StonX"] = self.next_price(self.current_price["StonX"])
            self.seq += 1

            return self.seq, self.ticker[0], self.current_price["StonX"], ts

    def process_order(self, user, order_type, ticker, amount):
        with self.lock:
            user_account = self.accounts[user]
            user_stocks = user_account["stocks"]
            stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})

            if ticker not in self.ticker or amount <= 0:
                return False, ticker, stock_info["amount"], stock_info["avg_price"], user_account["balance"]

            if order_type == protocol.BUY_ORDER:
                current_price = self.apply_price_impact(self.current_price[ticker], amount, impact_per_unit=0.0002)
                total_cost = amount * current_price

                # Sprawdzenie salda
                if user_account["balance"] >= total_cost:
                    old_amount = stock_info["amount"]
                    old_avg_price = stock_info["avg_price"]

                    # Nowa średnia cena zakupu
                    new_amount = old_amount + amount
                    new_avg_price = ((old_amount * old_avg_price) + total_cost) / new_amount if new_amount != 0 else 0.0

                    # Aktualizacja stanu
                    user_stocks[ticker] = {"amount": new_amount, "avg_price": new_avg_price}
                    user_account["balance"] -= total_cost

                    self.current_price[ticker] = current_price

                    return True, ticker, new_amount, new_avg_price, user_account["balance"]
                else:
                    stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})
                    return False, ticker, stock_info["amount"], stock_info["avg_price"], user_account["balance"]

            else:
                current_price = self.apply_price_impact(self.current_price[ticker], -amount, impact_per_unit=0.00025)
                stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})
                current_amount = stock_info["amount"]
                current_avg_price = stock_info["avg_price"]

                if current_amount >= amount:
                    new_amount = current_amount - amount

                    # Jeśli sprzedajemy wszystko, resetujemy avg_price
                    new_avg_price = current_avg_price if new_amount > 0 else 0.0

                    # Aktualizacja stanu
                    user_stocks[ticker] = {"amount": new_amount, "avg_price": new_avg_price}
                    user_account["balance"] += amount * current_price

                    self.current_price[ticker] = current_price

                    return True, ticker, -new_amount, new_avg_price, user_account["balance"]
                else:
                    return False, ticker, -current_amount, current_avg_price, user_account["balance"]

    def get_snapshot(self, user):
        with self.lock:
            return self.seq, self.history[-40000:], self.accounts[user]["balance"], self.accounts[user]["stocks"]
        
    def authenticate(self, login, password):
        if login in self.accounts and self.accounts[login]["password"] == password:
            return True
        return False

    def next_price(self, price):
        sigma = 0.02
        mu = 0.0
        dt = 1.0
        drift = (mu - 0.5 * sigma**2) * dt
        shock = sigma *math.sqrt(dt) * random.gauss(0, 1)
        return round(price * math.exp(drift + shock), 5)

    def apply_price_impact(self, price: float, amount: float, impact_per_unit: float) -> float:
        """
        price            – aktualna cena
        amount           – ilość (BUY > 0, SELL < 0)
        impact_per_unit  – procent zmiany ceny na 1 jednostkę (np. 0.001 = 0.1%)

        Zwraca nową cenę.
        """
        impact_pct = amount * impact_per_unit
        new_price = price * (1.0 + impact_pct)
        return max(new_price, 0.0001)
