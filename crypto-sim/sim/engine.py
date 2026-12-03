"""Motor: conecta el feed de mercado con las estrategias y sus cuentas virtuales."""
from __future__ import annotations

import importlib
import logging
import time
import tomllib
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from .broker import PaperAccount
from .metrics import summarize
from .models import Candle, CostModel, Quote, Trade
from .store import Store
from .strategy import Strategy

log = logging.getLogger("sim.engine")


@dataclass
class StrategyConfig:
    name: str
    cls: str  # "modulo:Clase"
    symbol: str
    interval: str
    params: dict = field(default_factory=dict)


DEFAULT_ENDPOINTS = [
    ("wss://stream.binance.com:9443", "https://api.binance.com"),
    # espejo oficial de datos públicos: funciona en regiones donde binance.com está bloqueado
    ("wss://data-stream.binance.vision", "https://data-api.binance.vision"),
]


@dataclass
class Config:
    initial_capital: float = 1000.0
    db_path: str = "data/sim.db"
    snapshot_seconds: int = 60
    costs: CostModel = field(default_factory=CostModel)
    strategies: list[StrategyConfig] = field(default_factory=list)
    # pares (websocket, REST) que se prueban en orden; el primero que responde gana
    endpoints: list[tuple[str, str]] = field(default_factory=lambda: list(DEFAULT_ENDPOINTS))

    @classmethod
    def load(cls, path: str) -> "Config":
        with open(path, "rb") as f:
            raw = tomllib.load(f)
        sim, bn = raw.get("sim", {}), raw.get("binance", {})
        cfg = cls(
            initial_capital=sim.get("initial_capital", 1000.0),
            db_path=sim.get("db_path", "data/sim.db"),
            snapshot_seconds=sim.get("snapshot_seconds", 60),
            costs=CostModel(**raw.get("costs", {})),
        )
        if "ws_url" in bn or "rest_url" in bn:  # endpoint fijo elegido a mano
            cfg.endpoints = [(bn.get("ws_url", DEFAULT_ENDPOINTS[0][0]),
                              bn.get("rest_url", DEFAULT_ENDPOINTS[0][1]))]
        names = set()
        for s in raw.get("strategy", []):
            sc = StrategyConfig(s["name"], s["class"], s["symbol"].upper(), s["interval"],
                                s.get("params", {}))
            if sc.name in names:
                raise ValueError(f"nombre de estrategia repetido: {sc.name}")
            names.add(sc.name)
            cfg.strategies.append(sc)
        if not cfg.strategies:
            raise ValueError("el config no tiene ninguna [[strategy]]")
        return cfg


def load_class(path: str) -> type[Strategy]:
    mod, _, name = path.partition(":")
    cls = getattr(importlib.import_module(mod), name)
    if not issubclass(cls, Strategy):
        raise TypeError(f"{path} no hereda de Strategy")
    return cls


class Engine:
    def __init__(self, cfg: Config, store: Store, reset: bool = False, mode: str = "live"):
        self.cfg = cfg
        self.store = store
        self.mode = mode
        self.now = 0
        self.started = False
        self.started_wall = time.time()
        self.errors: dict[str, int] = {}
        self.strategies: list[Strategy] = []
        self.candles: dict[tuple[str, str], deque[Candle]] = {}
        self.live_candle: dict[tuple[str, str], Candle] = {}
        self.last_quote: dict[str, Quote] = {}
        self._last_snapshot = 0
        self._summary_cache: tuple[float, list] = (0.0, [])

        for sc in cfg.strategies:
            acc = PaperAccount(sc.name, cfg.initial_capital, cfg.costs)
            if reset:
                store.reset_account(sc.name)
            else:
                st = store.load_account(sc.name)
                if st:
                    acc.load_state(st)
                    log.info("cuenta %s restaurada (efectivo %.2f)", sc.name, acc.cash)
            acc.on_trade = self._on_trade
            strat = load_class(sc.cls)(sc.name, sc.symbol, sc.interval, acc, sc.params)
            strat.class_path = sc.cls
            self.strategies.append(strat)
            self.candles.setdefault((sc.symbol, sc.interval), deque(maxlen=1000))

    # ------------------------------------------------------------------ info
    @property
    def subscriptions(self) -> set[tuple[str, str]]:
        return set(self.candles)

    @property
    def symbols(self) -> set[str]:
        return {s for s, _ in self.candles}

    def get(self, name: str) -> Optional[Strategy]:
        return next((s for s in self.strategies if s.name == name), None)

    # ------------------------------------------------------------------ eventos
    def load_history(self, candles: list[Candle]) -> None:
        """Carga velas pasadas SIN operar (para que los indicadores arranquen con datos)."""
        for c in candles:
            self.on_candle(c, trade=False)

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        for s in self.strategies:
            try:
                s.on_start()
            except Exception:
                log.exception("error en on_start de %s", s.name)

    def on_quote(self, q: Quote) -> None:
        self.now = max(self.now, q.ts)
        self.last_quote[q.symbol] = q
        for s in self.strategies:
            if s.symbol == q.symbol:
                s.account.on_quote(q)
        if self.now - self._last_snapshot >= self.cfg.snapshot_seconds * 1000:
            self.snapshot()

    def on_partial_candle(self, c: Candle) -> None:
        self.live_candle[(c.symbol, c.interval)] = c

    def on_candle(self, c: Candle, trade: bool = True) -> None:
        key = (c.symbol, c.interval)
        buf = self.candles.get(key)
        if buf is None:
            return
        if buf and c.open_time <= buf[-1].open_time:
            return  # duplicada o vieja
        buf.append(c)
        self.live_candle.pop(key, None)
        for s in self.strategies:
            if (s.symbol, s.interval) != key:
                continue
            s.candles.append(c)
            if not trade or not self.started:
                continue
            s.now = max(self.now, c.close_time)
            try:
                s.on_candle(c)
            except Exception as e:  # una estrategia rota no frena a las demás
                self.errors[s.name] = self.errors.get(s.name, 0) + 1
                s.log(f"ERROR: {e!r}")
                log.exception("error en on_candle de %s", s.name)

    def _on_trade(self, t: Trade) -> None:
        self.store.add_trade(t)
        self.store.commit()
        s = self.get(t.account)
        if s:
            pnl = f" pnl={t.realized_pnl:+.2f}" if t.realized_pnl is not None else ""
            s.logs.append((t.ts, f"FILL {t.side.upper()} {t.qty:.6f} {t.symbol} @ {t.price:.2f} "
                                 f"fee={t.fee:.3f}{pnl} {t.tag}"))

    def snapshot(self, ts: Optional[int] = None) -> None:
        ts = ts or self.now
        self._last_snapshot = ts
        for s in self.strategies:
            q = self.last_quote.get(s.symbol)
            self.store.add_equity(s.name, ts, s.account.equity(), q.mid if q else None)
            self.store.save_account(s.name, s.account.to_state(), ts)
        self.store.commit()

    # ------------------------------------------------------------------ reportes
    def summary(self, cache_seconds: float = 0) -> list[dict]:
        t, cached = self._summary_cache
        if cache_seconds and time.time() - t < cache_seconds:
            return cached
        out = []
        for idx, s in enumerate(self.strategies):
            acc = s.account
            q = self.last_quote.get(s.symbol)
            m = summarize(acc.initial_capital, acc.equity(), self.store.equity(s.name),
                          self.store.trades(s.name), acc.fees_paid,
                          acc.bench_start.get(s.symbol), q.mid if q else None)
            pos = acc.positions.get(s.symbol)
            out.append({
                "name": s.name,
                "index": idx,  # orden del config: define el color en el dashboard
                "class": getattr(s, "class_path", type(s).__name__),
                "symbol": s.symbol,
                "interval": s.interval,
                "params": s.p,
                "cash": acc.cash,
                "position_qty": pos.qty if pos else 0.0,
                "position_avg_price": pos.avg_price if pos else None,
                "position_value": pos.qty * q.bid if pos and q else 0.0,
                "initial_capital": acc.initial_capital,
                "started_ts": acc.started_ts,
                "open_orders": [o.to_dict() for o in acc.open_orders],
                "errors": self.errors.get(s.name, 0),
                **m,
            })
        out.sort(key=lambda r: r["equity"], reverse=True)
        self._summary_cache = (time.time(), out)
        return out
