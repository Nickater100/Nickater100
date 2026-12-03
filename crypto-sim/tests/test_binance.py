import asyncio

import httpx
import pytest

from sim.engine import DEFAULT_ENDPOINTS, Config
from sim.feeds.binance import pick_endpoint

EPS = [("wss://bloqueado", "https://bloqueado"), ("wss://espejo", "https://espejo")]


def _client(status_by_host):
    def handler(req: httpx.Request):
        status = status_by_host[req.url.host]
        if status is None:
            raise httpx.ConnectError("sin conexión", request=req)
        return httpx.Response(status, json={})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def _pick(status_by_host):
    async with _client(status_by_host) as c:
        return await pick_endpoint(EPS, c)


def test_usa_el_primero_si_responde():
    assert asyncio.run(_pick({"bloqueado": 200, "espejo": 200})) == EPS[0]


@pytest.mark.parametrize("status", [451, 403, None])
def test_cae_al_espejo_si_el_primero_falla(status):
    assert asyncio.run(_pick({"bloqueado": status, "espejo": 200})) == EPS[1]


def test_error_claro_si_ninguno_responde():
    with pytest.raises(ConnectionError, match="451"):
        asyncio.run(_pick({"bloqueado": 451, "espejo": None}))


STRAT = ('[[strategy]]\nname = "bh"\nclass = "strategies.buy_hold:BuyHold"\n'
         'symbol = "BTCUSDT"\ninterval = "1m"\n')


def test_config_por_defecto_y_endpoint_fijo(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(STRAT)
    assert Config.load(str(p)).endpoints == DEFAULT_ENDPOINTS
    p.write_text('[binance]\nrest_url = "https://data-api.binance.vision"\n'
                 'ws_url = "wss://data-stream.binance.vision"\n' + STRAT)
    assert Config.load(str(p)).endpoints == [("wss://data-stream.binance.vision",
                                              "https://data-api.binance.vision")]
