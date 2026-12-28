# v0.4.0
# { "Depends": "py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0" }
import genlayer as gl
from genlayer.types import *
from dataclasses import dataclass
import json


# Market Pressure Oracle (v2 of "BTC Buy Pressure Light")
# Oraculo de presion de mercado (v2 de "BTC Buy Pressure Light")
#
# For any Binance USDT pair, it reads the last CLOSED 1-hour candle and records:
#   - buy pressure: share of volume that was aggressive buying (taker buy volume)
#   - price change of that candle (close vs open)
#   - a color (green / amber / red) and a RISK ALERT:
#       AGGRESSIVE_DROP  -> strong selling AND price falling hard
#       AGGRESSIVE_RALLY -> strong buying AND price rising hard
#       NONE             -> anything else
# Para cualquier par USDT de Binance lee la ultima vela de 1 hora YA CERRADA y guarda
# la presion compradora, el cambio de precio, un color y una ALERTA de riesgo.
#
# Consensus design / Diseno del consenso:
#   The LEADER measures the candle and reports {open_time, buy_bp, change_bp}.
#   Each VALIDATOR does not trust it blindly: it fetches its OWN newest closed
#   candle from Binance, recomputes both numbers and agrees only if the leader
#   reported exactly that candle (same open time, same numbers). An older candle
#   is always rejected, even if its numbers are right, so a stale reading can never
#   hide a newer alert. If leader and validator straddle an hour change they
#   disagree and the transaction simply fails; it can be sent again.
#   (gl.vm.run_nondet_default)
#   El LIDER mide la vela. Cada VALIDADOR pide a Binance SU ultima vela cerrada,
#   recalcula los numeros y solo esta de acuerdo si el lider informo exactamente
#   esa vela. Una vela anterior se rechaza siempre, aunque sus numeros sean ciertos.
#
# Units / Unidades: "bp" = basis points (1 % = 100 bp). Integers only, so every
# node gets exactly the same result. Solo enteros: todos obtienen el mismo resultado.

BINANCE_KLINES = "https://data-api.binance.vision/api/v3/klines"
HOUR_MS = 3_600_000
ALLOWED_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def _fetch_candles(symbol: str, limit: int) -> list:
    # Last `limit` 1h candles; the LAST one is the hour still in progress.
    # Las ultimas `limit` velas; la ULTIMA es la hora que aun no ha cerrado.
    url = f"{BINANCE_KLINES}?symbol={symbol}&interval=1h&limit={limit}"
    response = gl.nondet.web.get(url)
    if response.body is None:
        raise gl.vm.UserError("Empty response from Binance")
    return json.loads(response.body.decode("utf-8"))


def _fixed(text: str) -> int:
    # "84700.12" -> 8470012000000 (8 decimals as an integer, no float, no Decimal).
    # Convierte el texto de Binance a entero con 8 decimales: calculo exacto e igual en todos los nodos.
    whole, _, frac = str(text).partition(".")
    frac = (frac + "00000000")[:8]
    return int(whole) * 100_000_000 + int(frac)


def _measure(candle: list) -> dict:
    # Binance kline: [0] open time, [1] open, [4] close, [5] volume, [9] taker buy volume
    open_price = _fixed(candle[1])
    close_price = _fixed(candle[4])
    volume = _fixed(candle[5])
    taker_buy = _fixed(candle[9])
    if volume == 0:
        buy_bp = 5000  # no volume: treat as balanced / sin volumen: equilibrio
    else:
        buy_bp = taker_buy * 10000 // volume
    if open_price == 0:
        change_bp = 0
    else:
        diff = close_price - open_price
        change_bp = abs(diff) * 10000 // open_price  # truncate toward zero / truncar hacia cero
        if diff < 0:
            change_bp = -change_bp
    return {"open_time": int(candle[0]), "buy_bp": buy_bp, "change_bp": change_bp}


@gl.storage.allow
@dataclass
class Reading:
    open_time: u64      # start of the measured candle (ms) / inicio de la vela medida
    buy_bp: u256        # aggressive buying, 0-10000 / compra agresiva
    change_bp: i64      # price change of the candle / cambio de precio de la vela
    color: str          # "green" | "amber" | "red"
    alert: str          # "AGGRESSIVE_DROP" | "AGGRESSIVE_RALLY" | "NONE"


class MarketPressureOracle(gl.contract.Contract):
    # --- Storage / Memoria ---
    owner: Address
    green_level: u256         # % buy pressure for green / % de compra para verde
    red_level: u256           # % buy pressure for red / % de compra para rojo
    alert_pressure: u256      # % one-sided pressure for an alert / % de presion para alerta
    alert_move_bp: u256       # min price move for an alert (bp) / movimiento minimo (bp)
    readings: gl.storage.TreeMap[str, Reading]   # one reading per pair / una lectura por par

    def __init__(self, green_level: int, red_level: int, alert_pressure: int, alert_move_bp: int):
        self.owner = gl.message.sender_address
        self._set_levels(green_level, red_level, alert_pressure, alert_move_bp)

    # --- Levels (owner only) / Niveles (solo el dueno) ---
    def _set_levels(self, green_level: int, red_level: int, alert_pressure: int, alert_move_bp: int):
        if green_level > 100 or red_level >= green_level:
            raise gl.vm.UserError("Need 0 <= red_level < green_level <= 100")
        if alert_pressure <= 50 or alert_pressure > 100:
            raise gl.vm.UserError("alert_pressure must be between 51 and 100")
        if alert_move_bp <= 0 or alert_move_bp > 10000:
            raise gl.vm.UserError("alert_move_bp must be between 1 and 10000")
        self.green_level = u256(green_level)
        self.red_level = u256(red_level)
        self.alert_pressure = u256(alert_pressure)
        self.alert_move_bp = u256(alert_move_bp)

    @gl.public.write
    def set_levels(self, green_level: int, red_level: int, alert_pressure: int, alert_move_bp: int):
        if gl.message.sender_address != self.owner:
            raise gl.vm.UserError("Only the owner can change the levels")
        self._set_levels(green_level, red_level, alert_pressure, alert_move_bp)

    # --- Measure a pair with leader + validator / Medir un par con lider + validador ---
    @gl.public.write
    def update(self, symbol: str):
        # Input check: only short uppercase USDT pairs, so nothing odd reaches the URL.
        # Validacion: solo pares USDT cortos en mayusculas; nada raro llega a la URL.
        if not (6 <= len(symbol) <= 20) or not symbol.endswith("USDT"):
            raise gl.vm.UserError("Symbol must look like BTCUSDT")
        if any(c not in ALLOWED_CHARS for c in symbol):
            raise gl.vm.UserError("Symbol must be uppercase letters and digits")

        def leader_fn() -> dict:
            candles = _fetch_candles(symbol, 2)
            return _measure(candles[0])  # [0] = last closed hour / ultima hora cerrada

        def validator_fn(leader_result: gl.vm.Result) -> bool:
            if not isinstance(leader_result, gl.vm.Return):
                return False  # the leader failed / el lider fallo
            reported = leader_result.calldata
            candles = _fetch_candles(symbol, 2)
            newest_closed = candles[0]  # [1] is the hour in progress / [1] es la hora en curso
            # Exact match with the validator's own newest closed candle, nothing older.
            # Coincidencia exacta con la ultima vela cerrada del validador, nada anterior.
            if int(newest_closed[0]) != int(reported["open_time"]):
                return False  # different hour: older, newer or unknown / otra hora
            return _measure(newest_closed) == reported

        # Same call as GenLayer's own test contract (company_naming.py) for this SDK version.
        # La misma llamada que usa el contrato de prueba oficial de GenLayer para esta version.
        reading = gl.vm.run_nondet_default(leader_fn, validator_fn)

        # From here on: deterministic code / A partir de aqui: codigo determinista.
        previous = self.readings.get(symbol)
        if previous is not None and reading["open_time"] <= int(previous.open_time):
            raise gl.vm.UserError("This candle (or a newer one) is already recorded")

        buy_bp = int(reading["buy_bp"])
        change_bp = int(reading["change_bp"])
        sell_bp = 10000 - buy_bp

        if buy_bp >= int(self.green_level) * 100:
            color = "green"
        elif buy_bp <= int(self.red_level) * 100:
            color = "red"
        else:
            color = "amber"

        pressure_bp = int(self.alert_pressure) * 100
        move_bp = int(self.alert_move_bp)
        if sell_bp >= pressure_bp and change_bp <= -move_bp:
            alert = "AGGRESSIVE_DROP"
        elif buy_bp >= pressure_bp and change_bp >= move_bp:
            alert = "AGGRESSIVE_RALLY"
        else:
            alert = "NONE"

        self.readings[symbol] = Reading(
            open_time=u64(reading["open_time"]),
            buy_bp=u256(buy_bp),
            change_bp=i64(change_bp),
            color=color,
            alert=alert,
        )

    # --- Read, free / Leer, gratis ---
    @gl.public.view
    def get_reading(self, symbol: str) -> dict:
        r = self.readings.get(symbol)
        if r is None:
            return {}
        return {
            "symbol": symbol,
            "candle_open_time_ms": int(r.open_time),
            "buy_pct_bp": int(r.buy_bp),
            "sell_pct_bp": 10000 - int(r.buy_bp),
            "price_change_bp": int(r.change_bp),
            "color": r.color,
            "alert": r.alert,
        }

    @gl.public.view
    def get_status(self, symbol: str) -> str:
        r = self.readings.get(symbol)
        if r is None:
            return f"{symbol}: no data"
        return (
            f"{symbol} | Color: {r.color} | Alert: {r.alert} | "
            f"Buy: {int(r.buy_bp) / 100}% | Change: {int(r.change_bp) / 100}%"
        )

    @gl.public.view
    def get_levels(self) -> dict:
        return {
            "green_level": int(self.green_level),
            "red_level": int(self.red_level),
            "alert_pressure": int(self.alert_pressure),
            "alert_move_bp": int(self.alert_move_bp),
            "owner": self.owner.as_hex,
        }
