# Tests for Market Pressure Oracle (direct mode: no Docker, no network, milliseconds).
# Tests del Oraculo de presion de mercado (modo directo: sin Docker, sin red, en milisegundos).
#
# Binance is never called: every request is answered with fake candles (mock_web).
# Nunca se llama a Binance: cada peticion se responde con velas falsas (mock_web).
#
# Run / Ejecutar:  pytest tests/ -v

import json
from pathlib import Path

# The contract sits in the project folder, one level above tests/.
# El contrato esta en la carpeta del proyecto, un nivel por encima de tests/.
CONTRACT = str(Path(__file__).resolve().parent.parent / "market_pressure_oracle.py")
HOUR = 3_600_000
T0 = 1797512400000  # 17 Dec 2026, 14:00 Madrid (the real T7 candle / la vela real de T7)


def candle(open_time, open_, close, volume, taker_buy):
    # Binance kline format: [open time, open, high, low, close, volume, close time,
    #                        quote volume, trades, taker buy volume, taker buy quote, ignore]
    return [open_time, open_, "0", "0", close, volume, open_time + HOUR - 1,
            "0", 0, taker_buy, "0", "0"]


# Real candle from 17 Dec (checked by hand against Binance): buy 59.07 %, change -0.09 %
# Vela real del 17 dic (comprobada a mano): compra 59,07 %, cambio -0,09 %
REAL_T7 = candle(T0, "45607.24", "45564.43", "1104.06", "652.25")


def mock_binance(vm, closed_candles, open_time_in_progress):
    # Leader and validators both ask for limit=2: [last closed candle, hour in progress].
    # Lider y validadores piden limit=2: [ultima vela cerrada, hora en curso].
    in_progress = candle(open_time_in_progress, "1", "1", "1", "0.5")
    vm.clear_mocks()
    vm.mock_web(r"limit=2", {"status": 200, "body": json.dumps(closed_candles[-1:] + [in_progress])})


def deploy(direct_deploy):
    return direct_deploy(CONTRACT, 55, 45, 60, 150)


# ---------- Deploy and levels / Despliegue y niveles ----------

def test_deploy_sets_levels_and_owner(direct_deploy, direct_owner):
    oracle = deploy(direct_deploy)
    levels = oracle.get_levels()
    assert levels["green_level"] == 55
    assert levels["red_level"] == 45
    assert levels["alert_pressure"] == 60
    assert levels["alert_move_bp"] == 150


def test_no_data_for_unmeasured_pair(direct_deploy):  # T13
    oracle = deploy(direct_deploy)
    assert oracle.get_status("SOLUSDT") == "SOLUSDT: no data"
    assert oracle.get_reading("SOLUSDT") == {}


# ---------- Measuring / Medir ----------

def test_update_real_candle_green_none(direct_vm, direct_deploy):  # T6-T8
    oracle = deploy(direct_deploy)
    prev = candle(T0 - HOUR, "45000", "45000", "100", "50")
    mock_binance(direct_vm, [prev, REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    r = oracle.get_reading("BTCUSDT")
    assert r["candle_open_time_ms"] == T0
    assert r["buy_pct_bp"] == 5907
    assert r["sell_pct_bp"] == 4093
    assert r["price_change_bp"] == -9
    assert r["color"] == "green"
    assert r["alert"] == "NONE"


def test_amber(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [candle(T0, "100", "100.5", "100", "50")], T0 + HOUR)
    oracle.update("ETHUSDT")
    assert oracle.get_reading("ETHUSDT")["color"] == "amber"


def test_red_and_aggressive_drop(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    # 30 % buy (70 % sell) and price -2 % -> red + AGGRESSIVE_DROP
    mock_binance(direct_vm, [candle(T0, "100", "98", "100", "30")], T0 + HOUR)
    oracle.update("BTCUSDT")
    r = oracle.get_reading("BTCUSDT")
    assert r["color"] == "red"
    assert r["alert"] == "AGGRESSIVE_DROP"
    assert r["price_change_bp"] == -200


def test_aggressive_rally(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    # 65 % buy and price +2 % -> green + AGGRESSIVE_RALLY
    mock_binance(direct_vm, [candle(T0, "100", "102", "100", "65")], T0 + HOUR)
    oracle.update("BTCUSDT")
    r = oracle.get_reading("BTCUSDT")
    assert r["color"] == "green"
    assert r["alert"] == "AGGRESSIVE_RALLY"


def test_strong_buying_without_price_move_is_no_alert(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    # 65 % buy but price only +0.5 % -> no alert (both conditions are needed)
    mock_binance(direct_vm, [candle(T0, "100", "100.5", "100", "65")], T0 + HOUR)
    oracle.update("BTCUSDT")
    assert oracle.get_reading("BTCUSDT")["alert"] == "NONE"


def test_pairs_are_stored_separately(direct_vm, direct_deploy):  # T9
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    mock_binance(direct_vm, [candle(T0, "100", "102.23", "100", "50.89")], T0 + HOUR)
    oracle.update("ETHUSDT")
    assert oracle.get_reading("BTCUSDT")["buy_pct_bp"] == 5907
    assert oracle.get_reading("ETHUSDT")["buy_pct_bp"] == 5089


# ---------- Things that must fail / Cosas que deben fallar ----------

def test_same_candle_twice_is_rejected(direct_vm, direct_deploy):  # T10
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    with direct_vm.expect_revert("already recorded"):
        oracle.update("BTCUSDT")
    assert oracle.get_reading("BTCUSDT")["candle_open_time_ms"] == T0


def test_newer_candle_is_accepted(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    mock_binance(direct_vm, [REAL_T7, candle(T0 + HOUR, "100", "100", "100", "50")], T0 + 2 * HOUR)
    oracle.update("BTCUSDT")
    assert oracle.get_reading("BTCUSDT")["candle_open_time_ms"] == T0 + HOUR


def test_bad_symbols_are_rejected(direct_vm, direct_deploy):  # T11
    oracle = deploy(direct_deploy)
    for bad in ["btcusdt", "BTC", "BTC-USDT", "BTCUSDT&x=1"]:
        with direct_vm.expect_revert("Symbol must"):
            oracle.update(bad)


def test_invalid_levels_are_rejected(direct_vm, direct_deploy):  # T12
    oracle = deploy(direct_deploy)
    with direct_vm.expect_revert("red_level < green_level"):
        oracle.set_levels(50, 60, 60, 150)
    with direct_vm.expect_revert("alert_pressure"):
        oracle.set_levels(55, 45, 50, 150)
    with direct_vm.expect_revert("alert_move_bp"):
        oracle.set_levels(55, 45, 60, 0)


def test_only_owner_can_change_levels(direct_vm, direct_deploy, direct_alice):
    oracle = deploy(direct_deploy)
    with direct_vm.prank(direct_alice):
        with direct_vm.expect_revert("Only the owner"):
            oracle.set_levels(60, 40, 60, 150)
    oracle.set_levels(60, 40, 70, 200)
    assert oracle.get_levels()["green_level"] == 60


# ---------- The custom validator / El validador propio ----------

def test_validator_agrees_with_honest_leader(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    assert direct_vm.run_validator() is True


def test_validator_rejects_a_lying_leader(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    fake = {"open_time": T0, "buy_bp": 9000, "change_bp": -9}
    assert direct_vm.run_validator(leader_result=fake) is False


def test_validator_rejects_previous_candle_after_hour_change(direct_vm, direct_deploy):
    # Leader measured the 14:00 candle; by the time the validator runs, 15:00 has closed too.
    # The validator only accepts its own newest closed candle, so it disagrees.
    # El lider midio la vela de las 14:00; cuando llega el validador ya cerro la de las 15:00.
    # El validador solo acepta su ultima vela cerrada, asi que no esta de acuerdo.
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    mock_binance(direct_vm, [REAL_T7, candle(T0 + HOUR, "1", "1", "1", "0.5")], T0 + 2 * HOUR)
    assert direct_vm.run_validator() is False


def test_validator_rejects_older_candle_that_hides_a_drop(direct_vm, direct_deploy):
    # Reviewer's case: no stored reading, the leader reports the OLDER closed candle
    # (honest numbers, alert NONE) while the newest closed candle is an AGGRESSIVE_DROP.
    # Caso del revisor: el lider informa la vela ANTERIOR (numeros ciertos, sin alerta)
    # mientras la ultima vela cerrada es una caida agresiva. Debe rechazarse.
    oracle = deploy(direct_deploy)
    drop = candle(T0 + HOUR, "100", "98", "100", "30")  # 70 % sell, -2 %
    mock_binance(direct_vm, [REAL_T7, drop], T0 + 2 * HOUR)
    oracle.update("BTCUSDT")
    assert oracle.get_reading("BTCUSDT")["alert"] == "AGGRESSIVE_DROP"
    older = {"open_time": T0, "buy_bp": 5907, "change_bp": -9}
    assert direct_vm.run_validator(leader_result=older) is False


def test_validator_rejects_stale_candle(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    old = {"open_time": T0 - 5 * HOUR, "buy_bp": 5907, "change_bp": -9}
    assert direct_vm.run_validator(leader_result=old) is False


def test_validator_rejects_failed_leader(direct_vm, direct_deploy):
    oracle = deploy(direct_deploy)
    mock_binance(direct_vm, [REAL_T7], T0 + HOUR)
    oracle.update("BTCUSDT")
    assert direct_vm.run_validator(leader_error=Exception("boom")) is False
