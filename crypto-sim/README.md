# Simulador Cripto — paper trading en tiempo real

Arrancás con **1000 USDT ficticios por estrategia**, programás reglas de compra/venta en
Python y el simulador las ejecuta contra **precios reales de Binance en tiempo real**, como
si estuvieras invirtiendo de verdad. Varias estrategias corren en paralelo sobre el mismo
feed, cada una con su propia cuenta, y un dashboard web (pensado también para el celular)
muestra el ranking, las curvas de capital y cada operación.

## Qué tan realista es

| Aspecto | Cómo se simula |
|---|---|
| Precio de ejecución | Compras al **ask**, ventas al **bid** (no al "último precio") |
| Comisiones | 0,1% por operación (configurable, maker/taker) |
| Slippage | 0,05% extra en órdenes a mercado y stops |
| Latencia | La orden se ejecuta con la primera cotización que llega 250 ms después |
| Órdenes límite | En el libro solo se llenan si el precio las **cruza**, no si las toca |
| Stops | Al dispararse se ejecutan a mercado: en un salto de precio se llenan peor que el stop |
| Mínimo por orden | 5 USDT, como Binance |
| Benchmark | Cada estrategia se compara contra "comprar y mantener" el mismo activo |

Hoy es solo **spot**: no hay apalancamiento ni posiciones cortas.

## Modos

```bash
python -m sim live      # tiempo real contra Binance + dashboard en http://127.0.0.1:8000
python -m sim demo      # mercado sintético acelerado, sin internet (para probar la interfaz)
python -m sim backtest --days 30          # mismas estrategias sobre datos históricos reales
python -m sim backtest --start 2025-01-01 --end 2025-06-30
```

- `live --reset` borra el historial y vuelve todas las cuentas a 1000 USDT.
- El estado se guarda en SQLite (`data/sim.db`): si se reinicia el servidor, cada cuenta sigue donde estaba.
- `demo --speed 300` acelera el tiempo (300 segundos simulados por segundo real).

**El mismo código de estrategia corre en los tres modos.** El flujo recomendado: primero
backtest para descartar ideas malas rápido, y después dejarla en `live` unas semanas antes
de pensar en plata real.

## Instalación

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m sim demo          # abrir http://127.0.0.1:8000
```

Tests: `pip install -r requirements-dev.txt && pytest`

## Cómo escribir una estrategia

Creá un archivo en `strategies/`, heredá de `Strategy` e implementá `on_candle`, que se
llama cada vez que **cierra** una vela:

```python
from sim.strategy import Strategy

class Breakout(Strategy):
    defaults = {"lookback": 48, "stop_loss": 0.02, "take_profit": 0.05}

    def on_candle(self, candle):
        maximo = self.highest(self.p["lookback"] + 1)
        if maximo is None:
            return  # todavía no hay historia suficiente
        if not self.position and not self.open_orders and candle.close >= maximo:
            self.buy(pct=0.95, stop_loss=self.p["stop_loss"], take_profit=self.p["take_profit"])
```

Y la agregás en `config.toml`:

```toml
[[strategy]]
name = "breakout_btc_15m"
class = "strategies.breakout:Breakout"
symbol = "BTCUSDT"
interval = "15m"
params = { lookback = 96 }
```

### Lo que tenés disponible dentro de la estrategia

| Datos | |
|---|---|
| `self.candles` | historial de velas (`open`, `high`, `low`, `close`, `volume`, `open_time`) |
| `self.closes` | lista de cierres |
| `self.price` | precio actual (punto medio bid/ask) |
| `self.position` | cantidad del activo que tenés (0 = sin posición) |
| `self.cash`, `self.equity` | efectivo y valor total de la cuenta |
| `self.open_orders` | órdenes pendientes |
| `self.p` | parámetros (los `defaults` pisados por los del config) |

| Indicadores | `offset=1` da el valor de la vela anterior |
|---|---|
| `self.sma(n)`, `self.ema(n)`, `self.rsi(n)` | medias y RSI |
| `self.stdev(n)`, `self.highest(n)`, `self.lowest(n)` | desvío, máximo y mínimo |
| `self.crossed_above(rapida, lenta, "ema")` | cruce alcista de medias (`crossed_below` para bajista) |

| Órdenes | |
|---|---|
| `self.buy(pct=0.5)` | compra a mercado con el 50% del efectivo (o `amount=` USDT, o `qty=`) |
| `self.buy(pct=1, limit=90000)` | compra límite |
| `self.buy(..., stop_loss=0.03, take_profit=0.06)` | cuelga SL/TP (OCO) al llenarse |
| `self.sell(pct=0.5)` / `self.sell()` | vende la mitad / todo |
| `self.sell(stop=85000)` | stop de venta manual |
| `self.sell_all()` | cancela SL/TP pendientes y cierra todo a mercado |
| `self.cancel_all()` | cancela todas las órdenes |
| `self.log("mensaje")` | aparece en el log del dashboard |

Si una estrategia tira una excepción no frena a las demás: el error se cuenta y se ve en el dashboard.

## Estrategias de ejemplo

- `buy_hold` — benchmark: compra al principio y nunca vende.
- `sma_cross` — tendencia: cruce de medias (EMA/SMA) con stop loss.
- `rsi_reversion` — reversión a la media: compra en sobreventa de RSI, solo sobre la media de 200.

No son recomendaciones: son puntos de partida para comparar.

## Métricas

Capital, retorno, **retorno vs buy & hold**, drawdown máximo, Sharpe (con 24 h o más de
datos), trades cerrados, win rate, ganancia y pérdida promedio, expectativa por trade,
profit factor y comisiones pagadas.

## Correrlo 24/7 en un servidor

```bash
git clone <repo> ~/crypto-sim && cd ~/crypto-sim
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
sudo cp deploy/crypto-sim.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now crypto-sim
```

Por defecto el dashboard escucha solo en `127.0.0.1`. Para verlo desde tu compu:
`ssh -L 8000:127.0.0.1:8000 usuario@servidor` y abrir http://127.0.0.1:8000. Para verlo
desde el celular, conviene ponerlo detrás de nginx con usuario/contraseña. El dashboard
es de solo lectura, pero muestra tus estrategias.

> **Binance y regiones:** si el servidor está en una región que Binance bloquea (por
> ejemplo EE.UU., responde error 451), el simulador lo detecta solo y pasa al espejo
> público oficial `binance.vision`, que tiene los mismos precios. En el log aparece
> `usando https://data-api.binance.vision (https://api.binance.com respondió 451)`.
> Para forzar un endpoint, descomentá `ws_url`/`rest_url` en `config.toml`.

## Estructura

```
sim/
  broker.py       cuenta virtual + motor de ejecución (fills, comisiones, SL/TP, OCO)
  strategy.py     clase base de estrategias
  engine.py       conecta feed -> estrategias -> cuentas; config; métricas por estrategia
  feeds/          binance.py (vivo e histórico), replay.py (backtest), synthetic.py (demo)
  store.py        SQLite
  metrics.py      drawdown, Sharpe, estadísticas de trades
  api.py          API HTTP + dashboard (static/index.html)
strategies/       tus estrategias
config.toml       capital, costos y estrategias activas
```
