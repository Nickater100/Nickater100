import math

import pytest

from sim.__main__ import run_backtest
from sim.engine import Config, Engine, StrategyConfig
from sim.feeds.synthetic import SyntheticMarket
from sim import indicators as ind
from sim.metrics import max_drawdown
from sim.models import INTERVAL_MS, Candle, CostModel
from sim.store import Store


def make_candles(prices, sym="BTCUSDT", itv="1m", t0=1_700_000_000_000):
    ms = INTERVAL_MS[itv]
    out = []
    for i, p in enumerate(prices):
        o = prices[i - 1] if i else p
        out.append(Candle(sym, itv, t0 + i * ms, o, max(o, p) * 1.001, min(o, p) * 0.999, p))
    return out


def cfg(*strats, **kw):
    return Config(costs=CostModel(**kw), strategies=list(strats), snapshot_seconds=60)


def test_indicators():
    assert ind.sma([1, 2, 3, 4], 2) == 3.5
    assert ind.sma([1], 2) is None
    assert ind.rsi(list(range(1, 30))) == 100.0
    assert ind.rsi(list(range(30, 1, -1))) == pytest.approx(0.0)
    assert 0 < ind.rsi([1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2]) < 100
    assert max_drawdown([100, 120, 90, 130]) == pytest.approx(-0.25)


def test_buy_hold_tracks_benchmark_minus_costs():
    prices = [100 * (1.001 ** i) for i in range(300)]
    c = cfg(StrategyConfig("bh", "strategies.buy_hold:BuyHold", "BTCUSDT", "1m"))
    e = Engine(c, Store())
    run_backtest(e, {("BTCUSDT", "1m"): make_candles(prices)}, spread=0.0001)
    [r] = e.summary()
    assert r["closed_trades"] == 0
    assert r["position_qty"] > 0
    # gana casi lo mismo que el activo, menos comisiones/slippage/spread
    assert r["return_pct"] < r["bench_return_pct"]
    assert r["return_pct"] > r["bench_return_pct"] - 1.0


def test_sma_cross_trades_on_trend_changes():
    up = [100 + i for i in range(80)]
    down = [179 - i * 1.5 for i in range(80)]
    c = cfg(StrategyConfig("x", "strategies.sma_cross:SmaCross", "BTCUSDT", "1m",
                           {"fast": 5, "slow": 20, "kind": "sma", "stop_loss": 0}))
    e = Engine(c, Store())
    # arrancar en baja para que haya un cruce alcista
    prices = [120 - i * 0.5 for i in range(40)] + up + down
    run_backtest(e, {("BTCUSDT", "1m"): make_candles(prices)})
    trades = e.store.trades("x")
    sides = [t["side"] for t in reversed(trades)]
    assert sides[:2] == ["buy", "sell"]


def test_strategy_error_does_not_crash_engine(tmp_path):
    mod = tmp_path / "rota.py"
    mod.write_text("from sim.strategy import Strategy\n"
                   "class Rota(Strategy):\n"
                   "    def on_candle(self, c):\n"
                   "        raise RuntimeError('boom')\n")
    import sys
    sys.path.insert(0, str(tmp_path))
    try:
        c = cfg(StrategyConfig("rota", "rota:Rota", "BTCUSDT", "1m"),
                StrategyConfig("bh", "strategies.buy_hold:BuyHold", "BTCUSDT", "1m"))
        e = Engine(c, Store())
        run_backtest(e, {("BTCUSDT", "1m"): make_candles([100] * 10)})
        assert e.errors["rota"] == 10
        assert e.get("bh").position > 0
    finally:
        sys.path.remove(str(tmp_path))


def test_persistence_restores_accounts(tmp_path):
    db = str(tmp_path / "s.db")
    c = cfg(StrategyConfig("bh", "strategies.buy_hold:BuyHold", "BTCUSDT", "1m"))
    e = Engine(c, Store(db))
    run_backtest(e, {("BTCUSDT", "1m"): make_candles([100] * 30)})
    qty = e.get("bh").position
    e2 = Engine(c, Store(db))
    assert e2.get("bh").position == pytest.approx(qty)
    assert len(e2.store.trades("bh")) == 1
    e3 = Engine(c, Store(db), reset=True)
    assert e3.get("bh").position == 0 and e3.get("bh").cash == 1000


def test_multi_interval_and_synthetic_demo_run():
    c = cfg(StrategyConfig("bh", "strategies.buy_hold:BuyHold", "BTCUSDT", "1m"),
            StrategyConfig("rsi", "strategies.rsi_reversion:RsiReversion", "BTCUSDT", "5m",
                           {"trend": 0}),
            StrategyConfig("ema", "strategies.sma_cross:SmaCross", "ETHUSDT", "15m"))
    e = Engine(c, Store(), mode="demo")
    m = SyntheticMarket(e.symbols, e.subscriptions, seed=1, start_ms=1_700_000_000_000)
    e.load_history(m.history(100))
    e.start()
    n_candles = 0
    for _ in range(3000):
        for kind, ev in m.step(30_000):
            if kind == "quote":
                e.on_quote(ev)
            elif kind == "candle":
                e.on_candle(ev)
                n_candles += 1
    rows = {r["name"]: r for r in e.summary()}
    assert set(rows) == {"bh", "rsi", "ema"}
    assert n_candles > 0
    assert all(math.isfinite(r["equity"]) and r["equity"] > 0 for r in rows.values())
    assert len(e.candles[("ETHUSDT", "15m")]) > 100
