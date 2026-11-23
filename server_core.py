import threading
import time
import math
import random
import protocol
import json
import os

# Liczba ticków w okresowym snapshocie (20 B/tick): 1000 ~ 20 KB, 10000 ~ 200 KB, 50000 ~ 1 MB
SNAP_LIMIT = int(os.environ.get("STONX_SNAP_LIMIT", "10000"))
HISTORY_FILE = os.environ.get("STONX_HISTORY_FILE", "output.json")

class ExchangeEngine:
    def __init__(self):
        self.lock = threading.Lock()
        self.active_clients = {}
        self.running = True
        self.seq = 0
        self.current_price = {"StonX" : 25000.0}
        self.base_volatility = 0.02
        self.current_volatility = 0.02
        self.current_trend = 0.0001
        self.target_trend = 0.0001
        self.regime = 0
        self.regime_duration = 0
        self.sentiment = 0.0
        self.history = []
        self.ticker = ["StonX"]

        self.static_history = []

        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as plik:
                self.history = json.load(plik)
        except FileNotFoundError:
            self.history = []   # gen_history.py tworzy plik z historią

        if self.history:
            self.seq = self.history[-1][2]
            self.current_price["StonX"] = self.history[-1][1]

        self.accounts = {
            "admin": {"nick": "TEST", "password": "admin", "balance": 10000000.0,
                      "stocks": {"StonX": {"amount": 100000, "avg_price": self.current_price["StonX"]}}},
            "oliwier": {"nick": "TEST", "password": "oliwier", "balance": 1000000.0,
                      "stocks": {"StonX": {"amount": 500, "avg_price": self.current_price["StonX"]}}},
            "kacper": {"nick": "TEST", "password": "kacper", "balance": 0.0,
                      "stocks": {"StonX": {"amount": 1000, "avg_price": self.current_price["StonX"]}}}
        }

    def update_price(self):
        with self.lock:
            ts = time.time()
            self.current_price["StonX"] = self.next_price(self.current_price["StonX"])
            self.seq += 1
            self.history.append((ts, self.current_price["StonX"], self.seq))

            return self.seq, self.ticker[0], self.current_price["StonX"], ts

    def process_order(self, user, order_type, ticker, amount):
        with self.lock:
            user_account = self.accounts[user]
            user_stocks = user_account["stocks"]
            stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})

            if ticker not in self.ticker or amount <= 0:
                return False, ticker, stock_info["amount"], stock_info["avg_price"], user_account["balance"]

            if order_type == protocol.BUY_ORDER:
                current_price = self.current_price[ticker]
                total_cost = amount * current_price

                if user_account["balance"] >= total_cost:
                    current_price = self.apply_price_impact(ticker, amount, 0)
                    old_amount = stock_info["amount"]
                    old_avg_price = stock_info["avg_price"]

                    new_amount = old_amount + amount
                    new_avg_price = ((old_amount * old_avg_price) + total_cost) / new_amount if new_amount != 0 else 0.0

                    user_stocks[ticker] = {"amount": new_amount, "avg_price": new_avg_price}
                    user_account["balance"] -= total_cost

                    self.current_price[ticker] = current_price

                    return True, ticker, new_amount, new_avg_price, user_account["balance"]
                else:
                    stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})
                    return False, ticker, stock_info["amount"], stock_info["avg_price"], user_account["balance"]

            else:
                stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})
                current_amount = stock_info["amount"]
                current_avg_price = stock_info["avg_price"]

                if current_amount >= amount:
                    current_price = self.apply_price_impact(ticker, amount, 1)
                    new_amount = current_amount - amount

                    new_avg_price = current_avg_price if new_amount > 0 else 0.0

                    user_stocks[ticker] = {"amount": new_amount, "avg_price": new_avg_price}
                    user_account["balance"] += amount * current_price

                    self.current_price[ticker] = current_price

                    return True, ticker, -new_amount, new_avg_price, user_account["balance"]
                else:
                    return False, ticker, -current_amount, current_avg_price, user_account["balance"]

    def get_snapshot(self, user, missing_seqs=None, limit=None):
        limit = SNAP_LIMIT if limit is None else limit
        with self.lock:
            if missing_seqs:
                requested_history = []
                if self.history:
                    first_seq = self.history[0][2]
                    for s in missing_seqs:
                        idx = s - first_seq
                        if 0 <= idx < len(self.history):
                            requested_history.append(self.history[idx])
            else:
                requested_history = self.history[-limit:]

            user_account = self.accounts[user]
            return requested_history, user_account["balance"], user_account["stocks"]

    def authenticate(self, login, password):
        import security   # porównanie w stałym czasie; scrypt, gdy STONX_PW_HASH=1
        return login in self.accounts and security.check_password(self.accounts[login]["password"], password)

    def _update_regime(self):
        """Simulates sentiment changes"""
        self.regime_duration -= 1

        if self.regime_duration <= 0:
            rand = random.random()
            if rand < 0.5:
                self.regime = 0
                self.target_trend = 0.0
                self.regime_duration = random.randint(20, 100)
            elif rand < 0.8:
                self.regime = 1
                self.target_trend = 0.0005
                self.regime_duration = random.randint(10, 50)
            else:
                self.regime = -1
                self.target_trend = -0.0008
                self.regime_duration = random.randint(5, 30)

    def next_price(self, current_price):
        dt = 1.0

        self._update_regime()

        self.current_trend += (self.target_trend - self.current_trend) * 0.01

        target_vol = self.base_volatility
        if self.regime == -1:
            target_vol = self.base_volatility * 4.0
        elif self.regime == 1:
            target_vol = self.base_volatility * 1.5

        self.current_volatility += (target_vol - self.current_volatility) * 0.2

        shock = random.gauss(0, 1)

        if random.random() < 0.01:
            shock *= random.choice([+4, -6])

        drift = (self.current_trend - 0.5 * self.current_volatility ** 2) * dt
        diffusion = self.current_volatility * math.sqrt(dt) * shock

        new_price = current_price * math.exp(drift + diffusion)

        return max(0.01, round(new_price, 5))

    def apply_price_impact(self, ticker, amount, side):
        price = self.current_price[ticker]
        impact_factor = (amount / 100.0)

        if side == 1:  # SELL
            self.current_trend -= (impact_factor * 0.01)
            self.current_volatility += (impact_factor * 0.05)
            price *= (1.0 - (impact_factor * 0.005))
            if impact_factor > 0.5:
                self.regime = -1
                self.regime_duration = max(self.regime_duration, 10)

        elif side == 0:  # BUY
            self.current_trend += (impact_factor * 0.005)
            self.current_volatility += (impact_factor * 0.02)
            price *= (1.0 + (impact_factor * 0.003))
            if impact_factor > 0.5:
                self.regime = 1
                self.regime_duration = max(self.regime_duration, 10)

        return max(0.01, price)