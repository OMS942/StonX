import pyqtgraph as pg
import numpy as np

class CandlestickChart:
    """
    Wydajny wykres świecowy do PyQtGraph.
    Brak redraw(), brak clear(), brak lagów.
    """

    def __init__(self, plot_widget: pg.PlotWidget, max_candles: int = 500):
        self.plot = plot_widget
        self.max_candles = max_candles
        self.candles = []
        self.live_candle = None

        # wygląd
        self.plot.showGrid(x=True, y=True)
        self.plot.setLabel("left", "Cena")
        self.plot.setLabel("bottom", "Czas")

        # optymalizacje
        #self.plot.setClipToView(True)
        #self.plot.setDownsampling(auto=True)

        # ---------- elementy graficzne (TWORZONE RAZ) ----------
        self.wick_item = pg.PlotDataItem(pen=pg.mkPen(width=1))
        self.plot.addItem(self.wick_item)

        self.live_wick = pg.PlotDataItem(pen=pg.mkPen(width=2))
        self.plot.addItem(self.live_wick)

        self.live_bar = pg.BarGraphItem(
            x=[],
            height=[],
            y0=[],
            width=0.6,
            brushes=[]
        )
        self.plot.addItem(self.live_bar)

        self.bar_item = pg.BarGraphItem(
            x=[],
            height=[],
            y0=[],
            width=0.6,
            brushes=[]
        )
        self.plot.addItem(self.bar_item)

    # =========================================================

    def add_candle(self, candle):
        self.candles.append(candle)
        if len(self.candles) > self.max_candles:
            self.candles.pop(0)

        self._update_closed()

        self.live_candle = None
        self.live_wick.setData([], [])
        self.live_bar.setOpts(x=[], height=[], y0=[], brushes=[])

    # =========================================================

    def update_live_candle(self, candle):
        self.live_candle = candle
        self._update_live()

    # =========================================================

    def clear_chart(self):
        self.candles.clear()
        self.wick_item.setData([], [])
        self.bar_item.setOpts(x=[], height=[], y0=[], brushes=[])

    # =========================================================

    def _update_closed(self):
        wick_x = []
        wick_y = []

        xs = []
        heights = []
        bottoms = []
        brushes = []

        for i, c in enumerate(self.candles):
            bullish = c.close >= c.open
            color = (0, 200, 0) if bullish else (200, 0, 0)

            wick_x.extend([i, i, np.nan])
            wick_y.extend([c.low, c.high, np.nan])

            top = max(c.open, c.close)
            bottom = min(c.open, c.close)

            xs.append(i)
            heights.append(max(top - bottom, 1e-8))
            bottoms.append(bottom)
            brushes.append(pg.mkBrush(color))

        self.wick_item.setData(wick_x, wick_y)
        self.bar_item.setOpts(
            x=xs,
            height=heights,
            y0=bottoms,
            brushes=brushes
        )

    # =============================
    # RYSOWANIE LIVE
    # =============================
    def _update_live(self):
        if not self.live_candle:
            return

        i = len(self.candles)  # live świeca jest ZA ostatnią zamkniętą

        c = self.live_candle
        bullish = c.close >= c.open
        color = (0, 255, 0) if bullish else (255, 0, 0)

        # wick
        self.live_wick.setData(
            [i, i],
            [c.low, c.high],
            pen=pg.mkPen(color, width=2)
        )

        # body
        top = max(c.open, c.close)
        bottom = min(c.open, c.close)

        self.live_bar.setOpts(
            x=[i],
            height=[max(top - bottom, 1e-8)],
            y0=[bottom],
            brushes=[pg.mkBrush(color)]
        )



