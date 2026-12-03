"""API HTTP + dashboard web."""
from __future__ import annotations

import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .engine import Engine

STATIC = os.path.join(os.path.dirname(__file__), "static")


def create_app(engine: Engine, feed=None) -> FastAPI:
    app = FastAPI(title="Simulador Cripto", docs_url="/api/docs")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def strat(name: str):
        s = engine.get(name)
        if not s:
            raise HTTPException(404, f"no existe la estrategia {name}")
        return s

    @app.get("/")
    def index():
        return FileResponse(os.path.join(STATIC, "index.html"))

    @app.get("/api/status")
    def status():
        return {
            "mode": engine.mode,
            "now": engine.now,
            "connected": getattr(feed, "connected", True),
            "prices": {s: {"bid": q.bid, "ask": q.ask, "ts": q.ts}
                       for s, q in engine.last_quote.items()},
        }

    @app.get("/api/strategies")
    def strategies():
        return engine.summary(cache_seconds=3)

    @app.get("/api/strategies/{name}/equity")
    def equity(name: str, points: int = 1500):
        strat(name)
        return [{"ts": t, "equity": e} for t, e in engine.store.equity_downsampled(name, points)]

    @app.get("/api/strategies/{name}/trades")
    def trades(name: str, limit: int = 200):
        strat(name)
        return engine.store.trades(name, limit)

    @app.get("/api/strategies/{name}/logs")
    def logs(name: str):
        s = strat(name)
        return [{"ts": t, "msg": m} for t, m in reversed(s.logs)]

    @app.get("/api/candles/{symbol}/{interval}")
    def candles(symbol: str, interval: str):
        buf = engine.candles.get((symbol.upper(), interval))
        if buf is None:
            raise HTTPException(404, "símbolo/intervalo no suscripto")
        out = [c.__dict__ for c in buf]
        live = engine.live_candle.get((symbol.upper(), interval))
        if live and (not buf or live.open_time > buf[-1].open_time):
            out.append(live.__dict__)
        return out

    return app
