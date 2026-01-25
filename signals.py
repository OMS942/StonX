from PySide6.QtCore import QObject, Signal

class ClientSignals(QObject):
    price_update = Signal(int, bytes, float, float)
    login_result = Signal(bool, str)
    snapshot = Signal(int, object, float, object)
    order_result = Signal(int, str, float, float, float)
    snapshot_req = Signal()

class CandleSignals(QObject):
    new_candle = Signal(object)
    live_candle = Signal(object)
    clear_chart = Signal()