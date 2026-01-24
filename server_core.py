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
        self.base_volatility = 0.02
        self.current_volatility = 0.02
        self.current_trend = 0.0001
        self.target_trend = 0.0001
        self.regime = 0
        self.regime_duration = 0
        self.sentiment = 0.0
        self.history = []
        self.ticker = ["StonX"]

        self.accounts = {
            "admin": {"nick": "TEST", "password": "admin", "balance": 1000000000000.0,
                      "stocks": {"StonX": {"amount": 1000000000, "avg_price": self.current_price["StonX"]}}},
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
                current_price = self.current_price[ticker]
                total_cost = amount * current_price

                # Sprawdzenie salda
                if user_account["balance"] >= total_cost:
                    current_price = self.apply_price_impact(ticker, amount, 0)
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
                stock_info = user_stocks.get(ticker, {"amount": 0.0, "avg_price": 0.0})
                current_amount = stock_info["amount"]
                current_avg_price = stock_info["avg_price"]

                if current_amount >= amount:
                    current_price = self.apply_price_impact(ticker, amount, 1)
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

    def _update_regime(self):
        """Symuluje zmianę nastrojów na rynku (Byk / Niedźwiedź / Nuda)"""
        self.regime_duration -= 1

        # Jeśli cykl się skończył, losujemy nowy
        if self.regime_duration <= 0:
            # Losujemy nowy stan: 60% nuda, 20% pompa, 20% zrzut
            rand = random.random()
            if rand < 0.6:
                self.regime = 0  # Boczniak
                self.target_trend = 0.0
                self.regime_duration = random.randint(20, 100)  # Trwa długo
            elif rand < 0.8:
                self.regime = 1  # Bull market
                self.target_trend = 0.0005  # Silny wzrost
                self.regime_duration = random.randint(10, 50)
            else:
                self.regime = -1  # Bear market
                self.target_trend = -0.0008  # Panika jest szybsza niż wzrosty
                self.regime_duration = random.randint(5, 30)  # Panika trwa krótko ale intensywnie

    def next_price(self, current_price):
        dt = 1.0

        # 1. Aktualizuj cykl rynkowy
        self._update_regime()

        # 2. Wygładzanie trendu (Trend nie zmienia się skokowo, ma inercję)
        # Dążymy do target_trend powoli (0.1 to współczynnik inercji)
        self.current_trend += (self.target_trend - self.current_trend) * 0.1

        # 3. Dynamiczna Zmienność (Volatility Clustering)
        # Jeśli jest krach (regime -1), zmienność rośnie 3x
        # Jeśli jest pompa (regime 1), zmienność rośnie 1.5x
        # Jeśli boczniak, wracamy do bazy
        target_vol = self.base_volatility
        if self.regime == -1:
            target_vol = self.base_volatility * 4.0  # Panika!
        elif self.regime == 1:
            target_vol = self.base_volatility * 1.5  # Euforia

        self.current_volatility += (target_vol - self.current_volatility) * 0.2

        # 4. Losowość (Szum) + Grube ogony (Black Swan)
        # Używamy standardowego Gaussa, ale czasem dorzucamy "Jump"
        shock = random.gauss(0, 1)

        # Szansa na "Black Swan" (nagły skok o 3 sigmy) - 1% szans
        if random.random() < 0.01:
            shock *= 5.0  # Wywali wykres w kosmos w górę lub w dół

        # 5. Matematyka GBM ze zmiennymi parametrami
        # mu = current_trend
        # sigma = current_volatility
        drift = (self.current_trend - 0.5 * self.current_volatility ** 2) * dt
        diffusion = self.current_volatility * math.sqrt(dt) * shock

        # Oblicz nową cenę
        new_price = current_price * math.exp(drift + diffusion)

        # Zabezpieczenie przed ujemną ceną (gdyby krypto spadło o 100%)
        return max(0.01, round(new_price, 5))

    def apply_price_impact(self, ticker, amount, side):
        price = self.current_price[ticker]
        """
                WPŁYW ZEWNĘTRZNY: Wywoływane, gdy gracz kupuje/sprzedaje.
                side: 0 dla BUY, 1 dla SELL
                """
        # Obliczamy siłę wpływu (np. 10 000 jednostek to 100% impactu bazowego)
        impact_factor = (amount / 1000.0)

        if side == 1:  # SELL - Panika
            # 1. Nagły skok trendu w dół (inicjuje pociągnięcie lawiny)
            self.current_trend -= (impact_factor * 0.01)
            # 2. Skok zmienności (strach)
            self.current_volatility += (impact_factor * 0.05)
            # 3. Natychmiastowe obniżenie ceny (slippage)
            price *= (1.0 - (impact_factor * 0.005))
            # 4. Jeśli sprzedaż była duża, wymuś przejście w tryb bessy
            if impact_factor > 0.1:
                self.regime = -1
                self.regime_duration = max(self.regime_duration, 10)

        elif side == 0:  # BUY - FOMO
            self.current_trend += (impact_factor * 0.005)
            self.current_volatility += (impact_factor * 0.02)
            price *= (1.0 + (impact_factor * 0.003))
            if impact_factor > 0.1:
                self.regime = 1
                self.regime_duration = max(self.regime_duration, 10)

        return max(0.01, price)