"""Cuenta virtual y motor de ejecución de órdenes (paper trading).

Reglas de realismo:
- Las compras a mercado se ejecutan al ASK (+ slippage) y las ventas al BID (- slippage).
- Una orden a mercado se ejecuta recién en la primera cotización que llega
  después de `latency_ms` desde que se envió.
- Una orden límite que queda "en el libro" solo se llena si el precio la CRUZA
  (ask < límite para comprar, bid > límite para vender), no si apenas la toca.
- Los stops se disparan al tocar el nivel y se ejecutan como orden a mercado,
  así que en un salto de precio se llenan peor que el stop (como en la realidad).
- Solo spot: no se puede vender lo que no se tiene ni comprar sin efectivo.
"""
from __future__ import annotations

from collections import deque
from typing import Callable, Optional

from .models import CostModel, Order, Position, Quote, Trade

EPS = 1e-12


class PaperAccount:
    def __init__(self, name: str, initial_capital: float, costs: CostModel):
        self.name = name
        self.initial_capital = initial_capital
        self.costs = costs
        self.cash = initial_capital
        self.positions: dict[str, Position] = {}
        self.open_orders: list[Order] = []
        self.fees_paid = 0.0
        self.last_quotes: dict[str, Quote] = {}
        self.bench_start: dict[str, float] = {}  # primer precio visto (para buy & hold)
        self.started_ts: Optional[int] = None
        self.recent_orders: deque[Order] = deque(maxlen=100)
        self.last_id = 0
        self.on_trade: Optional[Callable[[Trade], None]] = None

    # ------------------------------------------------------------------ consulta
    def position_qty(self, symbol: str) -> float:
        p = self.positions.get(symbol)
        return p.qty if p else 0.0

    def equity(self) -> float:
        """Valor de liquidación: efectivo + posiciones valuadas al bid."""
        total = self.cash
        for sym, pos in self.positions.items():
            q = self.last_quotes.get(sym)
            total += pos.qty * q.bid if q else pos.cost
        return total

    # ------------------------------------------------------------------ órdenes
    def submit(self, order: Order) -> Order:
        self.last_id += 1
        order.id = self.last_id
        if order.side not in ("buy", "sell"):
            raise ValueError(f"side inválido: {order.side}")
        if order.type == "limit" and not order.price:
            raise ValueError("una orden limit necesita price")
        if order.type == "stop" and not order.stop_price:
            raise ValueError("una orden stop necesita stop_price")
        if order.type not in ("market", "limit", "stop"):
            raise ValueError(f"tipo inválido: {order.type}")
        if order.side == "buy" and order.qty is None and order.amount is None:
            raise ValueError("una compra necesita qty o amount")
        self.open_orders.append(order)
        self.recent_orders.append(order)
        return order

    def cancel(self, order_id: int) -> bool:
        for o in self.open_orders:
            if o.id == order_id:
                self._close_order(o, "cancelled", "cancelada")
                return True
        return False

    def cancel_all(self, symbol: Optional[str] = None, side: Optional[str] = None) -> None:
        for o in list(self.open_orders):
            if (symbol is None or o.symbol == symbol) and (side is None or o.side == side):
                self._close_order(o, "cancelled", "cancelada")

    def _close_order(self, o: Order, status: str, reason: str = "") -> None:
        o.status = status
        o.reason = reason
        if o in self.open_orders:
            self.open_orders.remove(o)

    # ------------------------------------------------------------------ ejecución
    def on_quote(self, q: Quote) -> list[Trade]:
        self.last_quotes[q.symbol] = q
        self.bench_start.setdefault(q.symbol, q.mid)
        if self.started_ts is None:
            self.started_ts = q.ts
        trades: list[Trade] = []
        for o in list(self.open_orders):
            if o.symbol != q.symbol or o.status != "open":
                continue
            t = self._try_fill(o, q)
            if t:
                trades.append(t)
        return trades

    def _try_fill(self, o: Order, q: Quote) -> Optional[Trade]:
        c = self.costs
        if q.ts < o.created_ts + c.latency_ms:
            return None  # la orden todavía "no llegó" al exchange

        price: Optional[float] = None
        liquidity = "taker"
        if o.type == "market":
            price = q.ask * (1 + c.slippage) if o.side == "buy" else q.bid * (1 - c.slippage)
        elif o.type == "stop":
            if o.side == "sell" and q.bid <= o.stop_price:
                price = q.bid * (1 - c.slippage)
            elif o.side == "buy" and q.ask >= o.stop_price:
                price = q.ask * (1 + c.slippage)
        elif o.type == "limit":
            if o.side == "buy":
                if not o.rested and q.ask <= o.price:  # ejecutable al llegar: toma liquidez
                    price = min(q.ask * (1 + c.slippage), o.price)
                elif o.rested and q.ask < o.price:  # estaba en el libro y el precio la cruzó
                    price, liquidity = o.price, "maker"
            else:
                if not o.rested and q.bid >= o.price:
                    price = max(q.bid * (1 - c.slippage), o.price)
                elif o.rested and q.bid > o.price:
                    price, liquidity = o.price, "maker"
            if price is None:
                o.rested = True
        if price is None:
            return None
        return self._execute(o, price, liquidity, q.ts)

    def _execute(self, o: Order, price: float, liquidity: str, ts: int) -> Optional[Trade]:
        c = self.costs
        fee_rate = c.maker_fee if liquidity == "maker" else c.taker_fee
        if o.side == "buy":
            qty = o.qty if o.qty is not None else o.amount / (price * (1 + fee_rate))
            max_qty = self.cash / (price * (1 + fee_rate))
            qty = min(qty, max_qty)
            if qty * price < c.min_notional:
                self._close_order(o, "rejected", "efectivo insuficiente / monto menor al mínimo")
                return None
            notional = qty * price
            fee = notional * fee_rate
            self.cash -= notional + fee
            if self.cash < 0 and self.cash > -1e-6:
                self.cash = 0.0
            pos = self.positions.setdefault(o.symbol, Position())
            pos.qty += qty
            pos.cost += notional + fee
            realized = None
        else:
            held = self.position_qty(o.symbol)
            qty = held if o.qty is None else min(o.qty, held)
            if qty <= EPS or qty * price < c.min_notional:
                self._close_order(o, "rejected", "sin posición suficiente para vender")
                return None
            notional = qty * price
            fee = notional * fee_rate
            pos = self.positions[o.symbol]
            cost_out = pos.cost * (qty / pos.qty)
            proceeds = notional - fee
            realized = proceeds - cost_out
            self.cash += proceeds
            pos.qty -= qty
            pos.cost -= cost_out
            if pos.qty <= EPS or pos.qty * price < 1e-6:
                del self.positions[o.symbol]

        self.fees_paid += fee
        self._close_order(o, "filled")
        trade = Trade(self.name, ts, o.symbol, o.side, qty, price, fee, o.type,
                      liquidity, realized, o.tag)

        # OCO: si se llenó una, se cancelan sus hermanas
        if o.oco_group:
            for other in list(self.open_orders):
                if other.oco_group == o.oco_group:
                    self._close_order(other, "cancelled", "OCO: se ejecutó la otra pata")
        # sin posición, las ventas pendientes ya no tienen sentido
        if o.side == "sell" and o.symbol not in self.positions:
            self.cancel_all(o.symbol, "sell")
        # stop loss / take profit adjuntos a una compra
        if o.side == "buy" and (o.stop_loss or o.take_profit):
            group = f"oco-{o.id}"
            if o.stop_loss:
                self.submit(Order(0, o.symbol, "sell", "stop", ts, qty=qty,
                                  stop_price=price * (1 - o.stop_loss),
                                  oco_group=group, tag="stop_loss"))
            if o.take_profit:
                self.submit(Order(0, o.symbol, "sell", "limit", ts, qty=qty,
                                  price=price * (1 + o.take_profit), rested=True,
                                  oco_group=group, tag="take_profit"))
        if self.on_trade:
            self.on_trade(trade)
        return trade

    # ------------------------------------------------------------------ persistencia
    def to_state(self) -> dict:
        return {
            "initial_capital": self.initial_capital,
            "cash": self.cash,
            "positions": {s: {"qty": p.qty, "cost": p.cost} for s, p in self.positions.items()},
            "open_orders": [o.to_dict() for o in self.open_orders],
            "fees_paid": self.fees_paid,
            "bench_start": self.bench_start,
            "started_ts": self.started_ts,
            "last_id": self.last_id,
        }

    def load_state(self, st: dict) -> None:
        self.initial_capital = st["initial_capital"]
        self.cash = st["cash"]
        self.positions = {s: Position(**p) for s, p in st["positions"].items()}
        self.open_orders = [Order.from_dict(o) for o in st["open_orders"]]
        self.fees_paid = st["fees_paid"]
        self.bench_start = st.get("bench_start", {})
        self.started_ts = st.get("started_ts")
        self.last_id = st.get("last_id", 0)
