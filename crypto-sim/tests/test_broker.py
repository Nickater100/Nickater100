import pytest

from sim.broker import PaperAccount
from sim.models import CostModel, Order, Quote

S = "BTCUSDT"


def acct(**kw):
    costs = CostModel(**{"taker_fee": 0.001, "maker_fee": 0.001, "slippage": 0.0,
                         "latency_ms": 0, **kw})
    return PaperAccount("t", 1000.0, costs)


def q(bid, ask=None, ts=1000):
    return Quote(S, bid, ask if ask is not None else bid + 1, ts)


def test_market_buy_fills_at_ask_with_fee():
    a = acct(slippage=0.001)
    a.submit(Order(0, S, "buy", "market", 0, amount=500))
    [t] = a.on_quote(q(100, 101))
    assert t.price == pytest.approx(101 * 1.001)
    assert t.qty * t.price + t.fee == pytest.approx(500)
    assert a.cash == pytest.approx(500)
    assert a.position_qty(S) == pytest.approx(t.qty)


def test_cannot_spend_more_than_cash():
    a = acct()
    a.submit(Order(0, S, "buy", "market", 0, amount=5000))
    [t] = a.on_quote(q(100, 100))
    assert a.cash == pytest.approx(0, abs=1e-9)
    assert t.qty * t.price + t.fee == pytest.approx(1000)


def test_latency_delays_market_order():
    a = acct(latency_ms=250)
    a.submit(Order(0, S, "buy", "market", 1000, amount=100))
    assert a.on_quote(q(100, ts=1100)) == []
    assert len(a.on_quote(q(100, ts=1300))) == 1


def test_round_trip_realized_pnl_includes_both_fees():
    a = acct()
    a.submit(Order(0, S, "buy", "market", 0, amount=1000))
    a.on_quote(q(99, 100))
    a.submit(Order(0, S, "sell", "market", 0))
    [t] = a.on_quote(q(110, 111))
    # compra: 1000 -> qty = 1000/(100*1.001); venta a 110 con 0,1%
    qty = 1000 / (100 * 1.001)
    expected = qty * 110 * 0.999 - 1000
    assert t.realized_pnl == pytest.approx(expected)
    assert a.cash == pytest.approx(1000 + expected)
    assert S not in a.positions


def test_sell_without_position_is_rejected():
    a = acct()
    o = a.submit(Order(0, S, "sell", "market", 0))
    assert a.on_quote(q(100)) == []
    assert o.status == "rejected"


def test_resting_limit_buy_needs_price_to_cross():
    a = acct()
    o = a.submit(Order(0, S, "buy", "limit", 0, amount=500, price=95))
    assert a.on_quote(q(99, 100)) == []  # no ejecutable: queda en el libro
    assert o.rested
    assert a.on_quote(q(94, 95)) == []  # tocó 95 pero no cruzó
    [t] = a.on_quote(q(93, 94.5))
    assert t.price == 95 and t.liquidity == "maker"


def test_marketable_limit_takes_liquidity():
    a = acct()
    a.submit(Order(0, S, "buy", "limit", 0, amount=500, price=105))
    [t] = a.on_quote(q(99, 100))
    assert t.price == 100 and t.liquidity == "taker"


def test_stop_loss_gap_fills_at_bid_not_stop():
    a = acct()
    a.submit(Order(0, S, "buy", "market", 0, amount=1000, stop_loss=0.05))
    a.on_quote(q(99, 100))
    stops = [o for o in a.open_orders if o.type == "stop"]
    assert len(stops) == 1 and stops[0].stop_price == pytest.approx(95)
    assert a.on_quote(q(96, 97)) == []
    [t] = a.on_quote(q(90, 91))  # gap por debajo del stop
    assert t.price == 90
    assert t.realized_pnl < 0
    assert a.open_orders == []


def test_oco_take_profit_cancels_stop():
    a = acct()
    a.submit(Order(0, S, "buy", "market", 0, amount=1000, stop_loss=0.05, take_profit=0.05))
    a.on_quote(q(99, 100))
    assert len(a.open_orders) == 2
    [t] = a.on_quote(q(106, 107))  # cruza el TP en 105
    assert t.price == pytest.approx(105) and t.tag == "take_profit"
    assert a.open_orders == []


def test_equity_marks_at_bid():
    a = acct()
    a.submit(Order(0, S, "buy", "market", 0, amount=1000))
    a.on_quote(q(99, 100))
    assert a.equity() == pytest.approx(1000 / 100.1 * 99)


def test_state_roundtrip():
    a = acct()
    a.submit(Order(0, S, "buy", "market", 0, amount=500, stop_loss=0.05))
    a.on_quote(q(99, 100))
    b = acct()
    b.load_state(a.to_state())
    assert b.cash == a.cash
    assert b.position_qty(S) == a.position_qty(S)
    assert [o.id for o in b.open_orders] == [o.id for o in a.open_orders]
    new = b.submit(Order(0, S, "buy", "limit", 0, amount=10, price=1))
    assert new.id > max(o.id for o in a.open_orders)
