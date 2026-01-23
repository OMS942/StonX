class Candle:
    def __init__(self, start_ts, price):
        self.start = start_ts
        self.open = price
        self.high = price
        self.low = price
        self.close = price

    def update(self, price):
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price

    def merge(self, other):
        if self.start is None:
            self == other
        else:
            self.high = max(self.high, other.high)
            self.low = min(self.low, other.low)
            self.close = other.close

class TickAggregator:
    def __init__(self, interval):
        self.interval = interval
        self.current = None
        self.closed = []

    def on_tick(self, ts, price):
        timestamp = int(ts // self.interval) * self.interval

        if self.current is None:
            self.current = Candle(timestamp, price)
            return
        if timestamp == self.current.start:
            self.current.update(price)
        else:
            self.closed.append(self.current)
            self.current = Candle(timestamp, price)

    def current_candle(self):
        return self.current

class CandleAggregator:
    def __init__(self, interval):
        self.interval = interval
        self.current = None
        self.closed = []

    def on_candle(self, candle):
        timestamp = (candle.start // self.interval) * self.interval

        if self.current is None:
            self.current = Candle(timestamp, candle.open)
            self.current.high = candle.high
            self.current.low = candle.low
            self.current.close = candle.close
            return
        
        if self.current.start == timestamp:
            self.current.high = max(self.current.high, candle.high)
            self.current.low = min(self.current.low, candle.low)
            self.current.close = candle.close

        else:
            self.closed.append(self.current)
            self.current = Candle(timestamp, candle.open)
            self.current.high = candle.high
            self.current.low = candle.low
            self.current.close = candle.close

