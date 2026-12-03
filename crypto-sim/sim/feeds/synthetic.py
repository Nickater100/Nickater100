"""Mercado sintético (random walk) para el modo demo y los tests.

No sirve para evaluar estrategias (es azar puro), sino para ver el sistema
funcionando sin conexión a un exchange.
"""
from __future__ import annotations

import asyncio
import math
import random
import time

from ..models import INTERVAL_MS, Candle, Quote

START_PRICES = {"BTCUSDT": 95_000.0, "ETHUSDT": 3_500.0, "SOLUSDT": 200.0}


class SyntheticMarket:
    def __init__(self, symbols, intervals, seed: int | None = None, vol_daily: float = 0.035,
                 spread: float = 0.0001, start_ms: int | None = None):
        self.rng = random.Random(seed)
        self.prices = {s: START_PRICES.get(s, 100.0) for s in symbols}
        self.intervals = intervals  # {(sym, itv)}
        self.vol_ms = vol_daily / math.sqrt(86_400_000)
        self.spread = spread
        self.now = start_ms if start_ms is not None else int(time.time() * 1000)
        self.building: dict[tuple[str, str], Candle] = {}

    def history(self, n: int = 300) -> list[Candle]:
        """Velas pasadas para precalentar indicadores. Por símbolo se genera UN solo
        camino de precios (a la resolución del intervalo más chico) que termina en el
        precio actual, y se agrega a cada intervalo, así todo es coherente."""
        out = []
        for sym in self.prices:
            itvs = [i for s, i in self.intervals if s == sym]
            if not itvs:
                continue
            base = min(INTERVAL_MS[i] for i in itvs)
            span = max(INTERVAL_MS[i] for i in itvs) * n
            steps = span // base
            end = self.now // base * base
            # camino hacia atrás desde el precio actual
            path = [self.prices[sym]]
            for _ in range(steps):
                path.append(path[-1] * math.exp(self.rng.gauss(0, self.vol_ms * math.sqrt(base))))
            path.reverse()  # path[k] = precio en end - (steps - k) * base
            for itv in itvs:
                ms = INTERVAL_MS[itv]
                buckets: dict[int, list[float]] = {}
                for k, p in enumerate(path):
                    ts = end - (steps - k) * base
                    buckets.setdefault(ts // ms * ms, []).append(p)
                cur = end // ms * ms
                for ot, ps in sorted(buckets.items())[-n - 1:]:
                    if ot >= cur:
                        continue  # la vela actual todavía no cerró
                    out.append(Candle(sym, itv, ot, ps[0], max(ps), min(ps), ps[-1], 0.0))
        return sorted(out, key=lambda c: c.open_time)

    def step(self, dt_ms: int):
        """Avanza el tiempo y devuelve eventos [(tipo, obj)]."""
        events = []
        self.now += dt_ms
        for sym in self.prices:
            p = self.prices[sym] * math.exp(self.rng.gauss(0, self.vol_ms * math.sqrt(dt_ms)))
            self.prices[sym] = p
            h = self.spread / 2
            events.append(("quote", Quote(sym, p * (1 - h), p * (1 + h), self.now)))
            for (s, itv) in self.intervals:
                if s != sym:
                    continue
                ms = INTERVAL_MS[itv]
                ot = self.now // ms * ms
                c = self.building.get((s, itv))
                if c and c.open_time != ot:
                    events.append(("candle", c))
                    c = None
                if c is None:
                    c = Candle(s, itv, ot, p, p, p, p, 0.0)
                    self.building[(s, itv)] = c
                c.high, c.low, c.close = max(c.high, p), min(c.low, p), p
                events.append(("partial", c))
        return events


async def run_synthetic(engine, speed: float = 60.0, tick_ms: int = 500, seed=None):
    """Modo demo: `speed`=60 significa que pasa 1 minuto simulado por segundo real."""
    mkt = SyntheticMarket(engine.symbols, engine.subscriptions, seed=seed)
    engine.load_history(mkt.history())
    engine.start()
    while True:
        for kind, ev in mkt.step(int(tick_ms * speed)):
            if kind == "quote":
                engine.on_quote(ev)
            elif kind == "candle":
                engine.on_candle(ev)
            else:
                engine.on_partial_candle(ev)
        await asyncio.sleep(tick_ms / 1000)
