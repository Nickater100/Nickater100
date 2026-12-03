"""Persistencia en SQLite: estado de cuentas, trades y curva de capital."""
from __future__ import annotations

import json
import os
import sqlite3
from typing import Optional

from .models import Trade

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    name TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    updated_ts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,
    ts INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    price REAL NOT NULL,
    fee REAL NOT NULL,
    order_type TEXT NOT NULL,
    liquidity TEXT NOT NULL,
    realized_pnl REAL,
    tag TEXT
);
CREATE INDEX IF NOT EXISTS ix_trades_account ON trades(account, ts);
CREATE TABLE IF NOT EXISTS equity (
    account TEXT NOT NULL,
    ts INTEGER NOT NULL,
    equity REAL NOT NULL,
    price REAL
);
CREATE INDEX IF NOT EXISTS ix_equity_account ON equity(account, ts);
"""


class Store:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("PRAGMA journal_mode=WAL") if path != ":memory:" else None

    # ---------------------------------------------------------------- cuentas
    def save_account(self, name: str, state: dict, ts: int) -> None:
        self.db.execute(
            "INSERT INTO accounts(name, state, updated_ts) VALUES (?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET state=excluded.state, updated_ts=excluded.updated_ts",
            (name, json.dumps(state), ts))

    def load_account(self, name: str) -> Optional[dict]:
        r = self.db.execute("SELECT state FROM accounts WHERE name=?", (name,)).fetchone()
        return json.loads(r["state"]) if r else None

    def reset_account(self, name: str) -> None:
        for t in ("accounts", "trades", "equity"):
            col = "name" if t == "accounts" else "account"
            self.db.execute(f"DELETE FROM {t} WHERE {col}=?", (name,))
        self.db.commit()

    # ---------------------------------------------------------------- trades
    def add_trade(self, t: Trade) -> None:
        self.db.execute(
            "INSERT INTO trades(account, ts, symbol, side, qty, price, fee, order_type, "
            "liquidity, realized_pnl, tag) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (t.account, t.ts, t.symbol, t.side, t.qty, t.price, t.fee, t.order_type,
             t.liquidity, t.realized_pnl, t.tag))

    def trades(self, account: str, limit: Optional[int] = None) -> list[dict]:
        q = "SELECT * FROM trades WHERE account=? ORDER BY ts DESC, id DESC"
        args: tuple = (account,)
        if limit:
            q += " LIMIT ?"
            args += (limit,)
        return [dict(r) for r in self.db.execute(q, args)]

    # ---------------------------------------------------------------- equity
    def add_equity(self, account: str, ts: int, equity: float, price: Optional[float]) -> None:
        self.db.execute("INSERT INTO equity(account, ts, equity, price) VALUES (?,?,?,?)",
                        (account, ts, equity, price))

    def equity(self, account: str, since: Optional[int] = None) -> list[tuple[int, float]]:
        q = "SELECT ts, equity FROM equity WHERE account=?"
        args: tuple = (account,)
        if since:
            q += " AND ts >= ?"
            args += (since,)
        return [(r[0], r[1]) for r in self.db.execute(q + " ORDER BY ts", args)]

    def equity_downsampled(self, account: str, max_points: int = 1500) -> list[tuple[int, float]]:
        rows = self.equity(account)
        if len(rows) <= max_points:
            return rows
        step = len(rows) / max_points
        out = [rows[int(i * step)] for i in range(max_points)]
        if out[-1] != rows[-1]:
            out.append(rows[-1])
        return out

    def commit(self) -> None:
        self.db.commit()
