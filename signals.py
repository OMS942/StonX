class _Signal:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self, *args):
        for fn in self._slots:
            fn(*args)


class ClientSignals:
    def __init__(self):
        self.price_update = _Signal()
        self.login_result = _Signal()
        self.snapshot_req = _Signal()
        self.snapshot = _Signal()
        self.order_result = _Signal()