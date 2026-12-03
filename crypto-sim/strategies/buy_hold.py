"""Benchmark: compra al principio y no vende nunca.

Sirve de referencia: si una estrategia rinde menos que esto, no está agregando valor.
"""
from sim.strategy import Strategy


class BuyHold(Strategy):
    def on_candle(self, candle):
        if not self.position and not self.open_orders and self.cash > 10:
            self.buy(pct=0.999, tag="buy_hold")
