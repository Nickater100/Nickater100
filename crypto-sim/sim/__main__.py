"""Punto de entrada.

    python -m sim live      --config config.toml        # tiempo real contra Binance + dashboard
    python -m sim demo      --config config.toml        # mercado sintético acelerado (sin internet)
    python -m sim backtest  --config config.toml --days 30
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from datetime import datetime, timezone

from .engine import Config, Engine
from .store import Store

log = logging.getLogger("sim")


async def _serve(engine: Engine, feed_coro, feed, host: str, port: int) -> None:
    import uvicorn
    from .api import create_app

    app = create_app(engine, feed)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    log.info("dashboard en http://%s:%d", host, port)
    feed_task = asyncio.create_task(feed_coro)
    try:
        await server.serve()
    finally:
        feed_task.cancel()
        engine.snapshot()  # guardar estado al salir


def cmd_live(args, cfg: Config) -> None:
    from .feeds.binance import BinanceFeed

    engine = Engine(cfg, Store(cfg.db_path), reset=args.reset, mode="live")
    feed = BinanceFeed(engine, cfg.ws_url, cfg.rest_url)
    asyncio.run(_serve(engine, feed.run(), feed, args.host, args.port))


def cmd_demo(args, cfg: Config) -> None:
    from .feeds.synthetic import run_synthetic

    engine = Engine(cfg, Store(args.db or "data/demo.db"), reset=True, mode="demo")
    asyncio.run(_serve(engine, run_synthetic(engine, speed=args.speed), None, args.host, args.port))


def _parse_date(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def cmd_backtest(args, cfg: Config) -> None:
    from .feeds.binance import load_backtest_data

    end = _parse_date(args.end) if args.end else int(time.time() * 1000)
    start = _parse_date(args.start) if args.start else end - args.days * 86_400_000
    engine = Engine(cfg, Store(":memory:"), mode="backtest")
    data = asyncio.run(load_backtest_data(cfg.rest_url, engine.subscriptions, start, end))
    run_backtest(engine, data, spread=args.spread)
    print_report(engine, start, end)


def run_backtest(engine: Engine, data, spread: float = 0.0001) -> None:
    from .feeds.replay import replay_events

    engine.start()
    for kind, ev in replay_events(data, spread):
        if kind == "quote":
            engine.on_quote(ev)
        else:
            engine.on_candle(ev)
    engine.snapshot()


def _fmt(v, suffix="", nd=2):
    return "-" if v is None else f"{v:,.{nd}f}{suffix}"


def print_report(engine: Engine, start: int, end: int) -> None:
    d = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d")
    print(f"\nBacktest {d(start)} -> {d(end)}  (capital inicial {engine.cfg.initial_capital:,.0f} USDT)\n")
    cols = ["estrategia", "símbolo", "capital", "retorno", "vs B&H", "max DD", "trades",
            "win%", "expect.", "comisiones", "sharpe"]
    rows = []
    for r in engine.summary():
        rows.append([r["name"], f'{r["symbol"]} {r["interval"]}', _fmt(r["equity"]),
                     _fmt(r["return_pct"], "%"), _fmt(r["vs_bench_pct"], "%"),
                     _fmt(r["max_drawdown_pct"], "%"), str(r["closed_trades"]),
                     _fmt(r["win_rate"] * 100 if r["win_rate"] is not None else None, "%", 0),
                     _fmt(r["expectancy"]), _fmt(r["fees_paid"]), _fmt(r["sharpe"])])
    w = [max(len(c), *(len(x[i]) for x in rows)) for i, c in enumerate(cols)]
    print("  ".join(c.ljust(w[i]) for i, c in enumerate(cols)))
    print("  ".join("-" * x for x in w))
    for row in rows:
        print("  ".join(v.ljust(w[i]) for i, v in enumerate(row)))
    print()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="sim", description="Simulador de trading cripto")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("live", "demo", "backtest"):
        p = sub.add_parser(name)
        p.add_argument("--config", default="config.toml")
        p.add_argument("-v", "--verbose", action="store_true")
        if name in ("live", "demo"):
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=8000)
        if name == "live":
            p.add_argument("--reset", action="store_true",
                           help="borra el historial y arranca todas las cuentas de cero")
        if name == "demo":
            p.add_argument("--speed", type=float, default=60.0,
                           help="segundos simulados por segundo real (60 = 1 min/seg)")
            p.add_argument("--db")
        if name == "backtest":
            p.add_argument("--days", type=int, default=30)
            p.add_argument("--start", help="YYYY-MM-DD")
            p.add_argument("--end", help="YYYY-MM-DD")
            p.add_argument("--spread", type=float, default=0.0001,
                           help="spread bid/ask simulado (0.0001 = 0,01%%)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = Config.load(args.config)
    {"live": cmd_live, "demo": cmd_demo, "backtest": cmd_backtest}[args.cmd](args, cfg)


if __name__ == "__main__":
    main()
