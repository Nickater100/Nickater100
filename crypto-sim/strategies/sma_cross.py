"""Seguimiento de tendencia: cruce de medias móviles.

Compra cuando la media rápida cruza hacia arriba a la lenta y vende cuando
cruza hacia abajo. Stop loss opcional para cortar pérdidas.
"""
from sim.strategy import Strategy


class SmaCross(Strategy):
    defaults = {"fast": 20, "slow": 50, "kind": "ema", "stop_loss": 0.03, "size": 0.95}

    def on_candle(self, candle):
        p = self.p
        if self.open_orders and not self.position:
            return  # hay una compra en curso
        if not self.position and self.crossed_above(p["fast"], p["slow"], p["kind"]):
            self.buy(pct=p["size"], stop_loss=p["stop_loss"] or None, tag="cruce_alcista")
        elif self.position and self.crossed_below(p["fast"], p["slow"], p["kind"]):
            self.sell_all(tag="cruce_bajista")
