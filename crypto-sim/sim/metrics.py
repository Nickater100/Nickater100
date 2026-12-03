"""Métricas de rendimiento."""
from __future__ import annotations

import math
from typing import Optional, Sequence


def max_drawdown(equity: Sequence[float]) -> float:
    """Máxima caída desde un pico, como fracción negativa (-0.25 = -25%)."""
    peak, mdd = -math.inf, 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            mdd = min(mdd, e / peak - 1)
    return mdd


def sharpe(series: Sequence[tuple[int, float]], bucket_ms: int = 3_600_000) -> Optional[float]:
    """Sharpe anualizado (tasa libre de riesgo 0) usando retornos por hora.
    Necesita al menos 24 horas de datos."""
    if len(series) < 2:
        return None
    buckets: dict[int, float] = {}
    for ts, e in series:
        buckets[ts // bucket_ms] = e  # último valor de cada hora
    vals = [buckets[k] for k in sorted(buckets)]
    if len(vals) < 25:
        return None
    rets = [vals[i] / vals[i - 1] - 1 for i in range(1, len(vals)) if vals[i - 1] > 0]
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    if var <= 0:
        return None
    periods_per_year = 365 * 24 * 3_600_000 / bucket_ms
    return m / math.sqrt(var) * math.sqrt(periods_per_year)


def trade_stats(trades: Sequence[dict]) -> dict:
    """Estadísticas sobre las ventas (cada venta cierra total o parcialmente una posición)."""
    closed = [t["realized_pnl"] for t in trades if t["side"] == "sell" and t["realized_pnl"] is not None]
    wins = [x for x in closed if x > 0]
    losses = [x for x in closed if x <= 0]
    n = len(closed)
    gross_win, gross_loss = sum(wins), -sum(losses)
    return {
        "closed_trades": n,
        "win_rate": len(wins) / n if n else None,
        "avg_win": gross_win / len(wins) if wins else None,
        "avg_loss": -gross_loss / len(losses) if losses else None,
        "expectancy": sum(closed) / n if n else None,
        "profit_factor": gross_win / gross_loss if gross_loss > 0 else None,
    }


def summarize(initial: float, equity_now: float, series: Sequence[tuple[int, float]],
              trades: Sequence[dict], fees: float, bench_start: Optional[float],
              bench_now: Optional[float]) -> dict:
    ret = equity_now / initial - 1
    bench = bench_now / bench_start - 1 if bench_start and bench_now else None
    eq_values = [e for _, e in series] + [equity_now]
    return {
        "equity": equity_now,
        "return_pct": ret * 100,
        "bench_return_pct": bench * 100 if bench is not None else None,
        "vs_bench_pct": (ret - bench) * 100 if bench is not None else None,
        "max_drawdown_pct": max_drawdown(eq_values) * 100,
        "sharpe": sharpe(list(series)),
        "fees_paid": fees,
        "fills": len(trades),
        **trade_stats(trades),
    }
