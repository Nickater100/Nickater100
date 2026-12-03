"""Reversión a la media con RSI.

Compra cuando el RSI marca sobreventa y solo si el precio está sobre su media
larga (para no "agarrar cuchillos cayendo" en tendencias bajistas). Sale cuando
el RSI se normaliza, o por stop loss / take profit.
"""
from sim.strategy import Strategy


class RsiReversion(Strategy):
    defaults = {
        "period": 14, "oversold": 30, "exit": 55, "trend": 200,
        "stop_loss": 0.03, "take_profit": 0.04, "size": 0.95,
    }

    def on_candle(self, candle):
        p = self.p
        r = self.rsi(p["period"])
        if r is None:
            return
        if not self.position and not self.open_orders:
            trend = self.sma(p["trend"]) if p["trend"] else None
            if p["trend"] and trend is None:
                return  # todavía no hay historia suficiente para el filtro
            if r < p["oversold"] and (trend is None or candle.close > trend):
                self.buy(pct=p["size"], stop_loss=p["stop_loss"],
                         take_profit=p["take_profit"], tag=f"rsi={r:.0f}")
        elif self.position and r > p["exit"]:
            self.sell_all(tag=f"rsi={r:.0f}")
