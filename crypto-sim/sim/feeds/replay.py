"""Reproduce velas históricas como si fueran en vivo (para backtest).

De cada vela del intervalo más chico de un símbolo se generan 4 cotizaciones:
apertura -> extremo 1 -> extremo 2 -> cierre. Si la vela cerró al alza se asume
que primero hizo el mínimo y después el máximo (y al revés si cerró a la baja).
Es la convención estándar y es conservadora para stops y límites.
"""
from __future__ import annotations

import heapq
from typing import Iterator

from ..models import INTERVAL_MS, Candle, Quote


def quotes_from_candle(c: Candle, spread: float) -> list[Quote]:
    ms = INTERVAL_MS[c.interval]
    path = ([c.open, c.low, c.high, c.close] if c.close >= c.open
            else [c.open, c.high, c.low, c.close])
    times = [c.open_time + min(1000, ms // 10), c.open_time + ms // 3,
             c.open_time + 2 * ms // 3, c.close_time]
    h = spread / 2
    return [Quote(c.symbol, p * (1 - h), p * (1 + h), t) for p, t in zip(path, times)]


def replay_events(data: dict[tuple[str, str], list[Candle]], spread: float = 0.0001
                  ) -> Iterator[tuple[str, object]]:
    """Genera ("quote", Quote) y ("candle", Candle) en orden temporal."""
    streams = []
    base: dict[str, str] = {}
    for sym, itv in data:
        if sym not in base or INTERVAL_MS[itv] < INTERVAL_MS[base[sym]]:
            base[sym] = itv

    def quote_stream(sym: str, itv: str):
        for c in data[(sym, itv)]:
            for q in quotes_from_candle(c, spread):
                yield (q.ts, 0, "quote", q)

    def candle_stream(sym: str, itv: str):
        for c in data[(sym, itv)]:
            yield (c.close_time, 1, "candle", c)  # prioridad 1: después de la última cotización

    for sym, itv in base.items():
        streams.append(quote_stream(sym, itv))
    for key in data:
        streams.append(candle_stream(*key))
    for _, _, kind, ev in heapq.merge(*streams, key=lambda x: (x[0], x[1])):
        yield kind, ev
