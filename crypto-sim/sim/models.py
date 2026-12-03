"""Tipos de datos básicos del simulador."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional

INTERVAL_MS = {
    "1m": 60_000,
    "3m": 3 * 60_000,
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "30m": 30 * 60_000,
    "1h": 3_600_000,
    "2h": 2 * 3_600_000,
    "4h": 4 * 3_600_000,
    "1d": 86_400_000,
}


@dataclass
class Candle:
    symbol: str
    interval: str
    open_time: int  # ms
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @property
    def close_time(self) -> int:
        return self.open_time + INTERVAL_MS[self.interval] - 1


@dataclass
class Quote:
    """Mejor precio de compra (bid) y venta (ask) en un instante."""
    symbol: str
    bid: float
    ask: float
    ts: int  # ms

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass
class Order:
    id: int
    symbol: str
    side: str  # "buy" | "sell"
    type: str  # "market" | "limit" | "stop"
    created_ts: int
    qty: Optional[float] = None  # cantidad del activo (None en venta = todo)
    amount: Optional[float] = None  # monto en USDT (solo compras)
    price: Optional[float] = None  # precio límite
    stop_price: Optional[float] = None
    stop_loss: Optional[float] = None  # % (0.03 = 3%) a colgar al llenarse una compra
    take_profit: Optional[float] = None
    oco_group: Optional[str] = None
    tag: str = ""
    status: str = "open"  # open | filled | cancelled | rejected
    rested: bool = False  # ya estuvo en el libro sin ser ejecutable
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Order":
        return cls(**d)


@dataclass
class Trade:
    """Una ejecución (fill)."""
    account: str
    ts: int
    symbol: str
    side: str
    qty: float
    price: float
    fee: float
    order_type: str
    liquidity: str  # "maker" | "taker"
    realized_pnl: Optional[float] = None  # solo en ventas
    tag: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Position:
    qty: float = 0.0
    cost: float = 0.0  # costo total incluyendo comisiones de compra

    @property
    def avg_price(self) -> float:
        return self.cost / self.qty if self.qty else 0.0


@dataclass
class CostModel:
    taker_fee: float = 0.001  # 0,1%
    maker_fee: float = 0.001
    slippage: float = 0.0005  # 0,05% sobre el bid/ask en órdenes a mercado
    latency_ms: int = 250
    min_notional: float = 5.0  # mínimo por orden en USDT (como Binance)
