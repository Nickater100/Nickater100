"""Datos de mercado en vivo e históricos de Binance (endpoints públicos, sin API key).

- Cotizaciones (bid/ask) en tiempo real: stream `<symbol>@bookTicker`.
- Velas: stream `<symbol>@kline_<intervalo>`; la estrategia recibe la vela cuando cierra.
- Al conectar (y al reconectar) se bajan velas por REST para precalentar
  indicadores y rellenar huecos, sin operar sobre ellas.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time

import httpx
import websockets

from ..models import INTERVAL_MS, Candle, Quote

log = logging.getLogger("sim.binance")


def _kline_to_candle(symbol: str, interval: str, k: list) -> Candle:
    return Candle(symbol, interval, int(k[0]), float(k[1]), float(k[2]), float(k[3]),
                  float(k[4]), float(k[5]))


async def pick_endpoint(endpoints: list[tuple[str, str]],
                        client: httpx.AsyncClient | None = None) -> tuple[str, str]:
    """Devuelve el primer par (ws, rest) cuyo REST responde al ping.

    Binance contesta 451/403 desde regiones bloqueadas (p. ej. EE.UU.): en ese caso se
    pasa al siguiente, normalmente el espejo público `binance.vision`.
    """
    own = client is None
    client = client or httpx.AsyncClient(timeout=10)
    errors = []
    try:
        for ws, rest in endpoints:
            rest = rest.rstrip("/")
            try:
                r = await client.get(f"{rest}/api/v3/ping")
                if r.status_code == 200:
                    if errors:
                        log.info("usando %s (%s)", rest, "; ".join(errors))
                    return ws.rstrip("/"), rest
                errors.append(f"{rest} respondió {r.status_code}")
            except httpx.HTTPError as e:
                errors.append(f"{rest}: {e!r}")
    finally:
        if own:
            await client.aclose()
    raise ConnectionError("ningún endpoint de Binance responde: " + "; ".join(errors))


async def fetch_klines(rest_url: str, symbol: str, interval: str, start_ms: int | None = None,
                       end_ms: int | None = None, limit: int = 1000,
                       client: httpx.AsyncClient | None = None) -> list[Candle]:
    """Velas CERRADAS entre start_ms y end_ms (pagina de a 1000)."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=20)
    out: list[Candle] = []
    now = int(time.time() * 1000)
    try:
        params = {"symbol": symbol, "interval": interval, "limit": min(limit, 1000)}
        if start_ms is None:
            r = await client.get(f"{rest_url}/api/v3/klines", params=params)
            r.raise_for_status()
            out = [_kline_to_candle(symbol, interval, k) for k in r.json()]
        else:
            cur = start_ms
            end = end_ms or now
            while cur < end:
                p = {**params, "startTime": cur, "endTime": end, "limit": 1000}
                r = await client.get(f"{rest_url}/api/v3/klines", params=p)
                r.raise_for_status()
                rows = r.json()
                if not rows:
                    break
                out.extend(_kline_to_candle(symbol, interval, k) for k in rows)
                cur = int(rows[-1][0]) + INTERVAL_MS[interval]
                await asyncio.sleep(0.2)  # cuidar el rate limit
    finally:
        if own:
            await client.aclose()
    return [c for c in out if c.close_time < now]


async def load_backtest_data(endpoints: list[tuple[str, str]], subs, start_ms: int, end_ms: int,
                             cache_dir: str = "data/cache") -> dict[tuple[str, str], list[Candle]]:
    """Baja (o lee de caché) las velas históricas para un backtest."""
    os.makedirs(cache_dir, exist_ok=True)
    data = {}
    async with httpx.AsyncClient(timeout=30) as client:
        rest_url = None
        for sym, itv in sorted(subs):
            path = os.path.join(cache_dir, f"{sym}_{itv}_{start_ms}_{end_ms}.json")
            if os.path.exists(path):
                with open(path) as f:
                    data[(sym, itv)] = [Candle(**c) for c in json.load(f)]
                continue
            if rest_url is None:
                _, rest_url = await pick_endpoint(endpoints, client)
            log.info("descargando %s %s ...", sym, itv)
            candles = await fetch_klines(rest_url, sym, itv, start_ms, end_ms, client=client)
            candles = [c for c in candles if c.open_time < end_ms]
            with open(path, "w") as f:
                json.dump([c.__dict__ for c in candles], f)
            data[(sym, itv)] = candles
    return data


class BinanceFeed:
    def __init__(self, engine, endpoints: list[tuple[str, str]]):
        self.engine = engine
        self.endpoints = endpoints
        self.ws_url, self.rest_url = endpoints[0]
        self.connected = False
        self.last_msg_ts = 0.0

    def _streams(self) -> list[str]:
        s = [f"{sym.lower()}@bookTicker" for sym in self.engine.symbols]
        s += [f"{sym.lower()}@kline_{itv}" for sym, itv in self.engine.subscriptions]
        return sorted(s)

    async def _backfill(self) -> None:
        """Trae las últimas velas cerradas y las carga sin operar."""
        async with httpx.AsyncClient(timeout=20) as client:
            self.ws_url, self.rest_url = await pick_endpoint(self.endpoints, client)
            for sym, itv in self.engine.subscriptions:
                candles = await fetch_klines(self.rest_url, sym, itv, limit=1000, client=client)
                self.engine.load_history(candles)
                log.info("historial %s %s: %d velas", sym, itv, len(candles))

    async def run(self) -> None:
        backoff = 1
        while True:
            try:
                await self._backfill()
                self.engine.start()
                url = f"{self.ws_url}/stream?streams=" + "/".join(self._streams())
                async with websockets.connect(url, ping_interval=20, ping_timeout=60,
                                              max_size=2**20) as ws:
                    self.connected = True
                    backoff = 1
                    log.info("conectado a %s (%d streams)", self.ws_url, len(self._streams()))
                    async for raw in ws:
                        self.last_msg_ts = time.time()
                        self._handle(json.loads(raw))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("conexión con Binance caída: %r. Reintento en %ds", e, backoff)
            finally:
                self.connected = False
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    def _handle(self, msg: dict) -> None:
        stream, d = msg.get("stream", "").lower(), msg.get("data", {})
        now = int(time.time() * 1000)
        if stream.endswith("@bookticker"):
            self.engine.on_quote(Quote(d["s"], float(d["b"]), float(d["a"]), now))
        elif "@kline_" in stream:
            k = d["k"]
            c = Candle(k["s"], k["i"], int(k["t"]), float(k["o"]), float(k["h"]),
                       float(k["l"]), float(k["c"]), float(k["v"]))
            if k["x"]:
                self.engine.on_candle(c)
            else:
                self.engine.on_partial_candle(c)
