"""Indicadores técnicos simples (sin dependencias externas)."""
from __future__ import annotations

from typing import Optional, Sequence


def sma(values: Sequence[float], n: int) -> Optional[float]:
    if n <= 0 or len(values) < n:
        return None
    return sum(values[-n:]) / n


def ema(values: Sequence[float], n: int) -> Optional[float]:
    if n <= 0 or len(values) < n:
        return None
    k = 2 / (n + 1)
    e = sum(values[:n]) / n
    for v in values[n:]:
        e = v * k + e * (1 - k)
    return e


def rsi(values: Sequence[float], n: int = 14) -> Optional[float]:
    """RSI de Wilder."""
    if len(values) < n + 1:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = values[i] - values[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    avg_g, avg_l = gains / n, losses / n
    for i in range(n + 1, len(values)):
        d = values[i] - values[i - 1]
        avg_g = (avg_g * (n - 1) + max(d, 0)) / n
        avg_l = (avg_l * (n - 1) + max(-d, 0)) / n
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    rs = avg_g / avg_l
    return 100 - 100 / (1 + rs)


def stdev(values: Sequence[float], n: int) -> Optional[float]:
    if len(values) < n or n < 2:
        return None
    w = values[-n:]
    m = sum(w) / n
    return (sum((x - m) ** 2 for x in w) / (n - 1)) ** 0.5


def highest(values: Sequence[float], n: int) -> Optional[float]:
    return max(values[-n:]) if len(values) >= n else None


def lowest(values: Sequence[float], n: int) -> Optional[float]:
    return min(values[-n:]) if len(values) >= n else None
