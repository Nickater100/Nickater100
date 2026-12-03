"""Clase base para escribir estrategias.

Una estrategia hereda de `Strategy` y sobreescribe `on_candle`, que se llama
cada vez que CIERRA una vela del símbolo/intervalo configurado. Dentro tiene
helpers para indicadores y para enviar órdenes:

    class MiEstrategia(Strategy):
        defaults = {"rapida": 20, "lenta": 50}

        def on_candle(self, candle):
            if self.crossed_above(self.p["rapida"], self.p["lenta"]) and not self.position:
                self.buy(pct=0.95, stop_loss=0.03)
            elif self.crossed_below(self.p["rapida"], self.p["lenta"]) and self.position:
                self.sell_all()

El mismo código corre en backtest, demo y tiempo real.
"""
from __future__ import annotations

import logging
from collections import deque
from typing import Optional

from . import indicators as ind
from .broker import PaperAccount
from .models import Candle, Order

log = logging.getLogger("sim.strategy")


class Strategy:
    defaults: dict = {}
    history_size: int = 1000

    def __init__(self, name: str, symbol: str, interval: str, account: PaperAccount,
                 params: Optional[dict] = None):
        self.name = name
        self.symbol = symbol.upper()
        self.interval = interval
        self.account = account
        self.p = {**self.defaults, **(params or {})}
        self.candles: deque[Candle] = deque(maxlen=self.history_size)
        self.now: int = 0  # ms, lo setea el motor
        self.logs: deque[tuple[int, str]] = deque(maxlen=200)

    # ------------------------------------------------------------ para sobreescribir
    def on_start(self) -> None:
        """Se llama una vez, con el historial ya cargado."""

    def on_candle(self, candle: Candle) -> None:
        raise NotImplementedError

    # ------------------------------------------------------------ datos
    @property
    def closes(self) -> list[float]:
        return [c.close for c in self.candles]

    @property
    def price(self) -> float:
        q = self.account.last_quotes.get(self.symbol)
        if q:
            return q.mid
        return self.candles[-1].close if self.candles else 0.0

    @property
    def position(self) -> float:
        """Cantidad del activo que tenemos (0 si no hay posición)."""
        return self.account.position_qty(self.symbol)

    @property
    def cash(self) -> float:
        return self.account.cash

    @property
    def equity(self) -> float:
        return self.account.equity()

    @property
    def open_orders(self) -> list[Order]:
        return [o for o in self.account.open_orders if o.symbol == self.symbol]

    # ------------------------------------------------------------ indicadores
    def sma(self, n: int, offset: int = 0) -> Optional[float]:
        c = self.closes
        return ind.sma(c[:len(c) - offset] if offset else c, n)

    def ema(self, n: int, offset: int = 0) -> Optional[float]:
        c = self.closes
        return ind.ema(c[:len(c) - offset] if offset else c, n)

    def rsi(self, n: int = 14, offset: int = 0) -> Optional[float]:
        c = self.closes
        return ind.rsi(c[:len(c) - offset] if offset else c, n)

    def stdev(self, n: int) -> Optional[float]:
        return ind.stdev(self.closes, n)

    def highest(self, n: int) -> Optional[float]:
        return ind.highest([c.high for c in self.candles], n)

    def lowest(self, n: int) -> Optional[float]:
        return ind.lowest([c.low for c in self.candles], n)

    def crossed_above(self, fast: int, slow: int, kind: str = "sma") -> bool:
        f = getattr(self, kind)
        a, b, a0, b0 = f(fast), f(slow), f(fast, 1), f(slow, 1)
        return None not in (a, b, a0, b0) and a0 <= b0 and a > b

    def crossed_below(self, fast: int, slow: int, kind: str = "sma") -> bool:
        f = getattr(self, kind)
        a, b, a0, b0 = f(fast), f(slow), f(fast, 1), f(slow, 1)
        return None not in (a, b, a0, b0) and a0 >= b0 and a < b

    # ------------------------------------------------------------ órdenes
    def buy(self, pct: Optional[float] = None, amount: Optional[float] = None,
            qty: Optional[float] = None, limit: Optional[float] = None,
            stop: Optional[float] = None, stop_loss: Optional[float] = None,
            take_profit: Optional[float] = None, tag: str = "") -> Order:
        """Compra. Indicá UNO de: pct (fracción del efectivo), amount (USDT) o qty.
        limit/stop cambian el tipo de orden. stop_loss/take_profit son % (0.03 = 3%)
        que se cuelgan automáticamente como OCO cuando se llena la compra."""
        if pct is not None:
            amount = self.account.cash * pct
        otype = "limit" if limit else "stop" if stop else "market"
        o = Order(0, self.symbol, "buy", otype, self.now, qty=qty, amount=amount,
                  price=limit, stop_price=stop, stop_loss=stop_loss,
                  take_profit=take_profit, tag=tag)
        self.log(f"BUY {otype} " + (f"qty={qty}" if qty else f"monto={amount:.2f}")
                 + (f" limit={limit}" if limit else "") + (f" stop={stop}" if stop else ""))
        return self.account.submit(o)

    def sell(self, pct: Optional[float] = None, qty: Optional[float] = None,
             limit: Optional[float] = None, stop: Optional[float] = None, tag: str = "") -> Order:
        """Vende. pct = fracción de la posición; sin pct ni qty vende todo."""
        if pct is not None:
            qty = self.position * pct
        otype = "limit" if limit else "stop" if stop else "market"
        o = Order(0, self.symbol, "sell", otype, self.now, qty=qty, price=limit,
                  stop_price=stop, tag=tag)
        self.log(f"SELL {otype} qty={'todo' if qty is None else f'{qty:.6f}'}")
        return self.account.submit(o)

    def sell_all(self, tag: str = "") -> Order:
        """Cancela las ventas pendientes (SL/TP) y vende toda la posición a mercado."""
        self.account.cancel_all(self.symbol, "sell")
        return self.sell(tag=tag)

    def cancel_all(self) -> None:
        self.account.cancel_all(self.symbol)

    def log(self, msg: str) -> None:
        self.logs.append((self.now, msg))
        log.debug("[%s] %s", self.name, msg)
