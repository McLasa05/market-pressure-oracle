# Market Pressure Oracle

*An Intelligent Contract on GenLayer that measures buy/sell pressure on any Binance USDT pair and raises a risk alert.*

> v2 of [BTC Buy Pressure Light](https://github.com/McLasa05/btc-buy-pressure-light).

---

## What it does

For a pair such as `BTCUSDT`, the contract reads the **last closed 1-hour candle** from Binance and stores:

| Field | Meaning |
|---|---|
| `buy_pct_bp` | Share of the volume that was **aggressive buying** (taker buy volume), in basis points (5907 = 59.07 %) |
| `price_change_bp` | Price change of that candle, close vs open (−9 = −0.09 %) |
| `color` | `green` (buy ≥ 55 %), `red` (buy ≤ 45 %), `amber` in between |
| `alert` | `AGGRESSIVE_RALLY` (buy ≥ 60 % **and** price ≥ +1.5 %), `AGGRESSIVE_DROP` (sell ≥ 60 % **and** price ≤ −1.5 %), otherwise `NONE` |

One reading is kept **per pair**, and a candle can never be recorded twice or replaced by an older one.

Why both numbers? Pressure and price do not always move together: in testing, BTC had 59 % aggressive buying while the price **fell** 0.09 %, and ETH rose 2.23 % with balanced pressure. The alert fires only when both agree.

---

## How consensus works

Data from the web is non-deterministic, so the contract uses `gl.vm.run_nondet_default(leader_fn, validator_fn)` with a **custom validator**:

1. **Leader**: fetches the last closed candle and reports `{open_time, buy_bp, change_bp}`.
2. **Validators**: do not trust the leader. Each one fetches **its own newest closed candle**, recomputes both numbers and agrees only if the leader reported **exactly that candle** (same open time, same numbers).
3. **No older candles**: a report about any other hour is rejected, even if its numbers are correct. A stale but honest reading can never hide a newer `AGGRESSIVE_DROP` or `AGGRESSIVE_RALLY`. If leader and validators run on opposite sides of an hour change they disagree, the transaction fails and nothing is stored; it can simply be sent again.
4. **Integers only**: prices are converted to 8-decimal integers (no float, no `Decimal`), so every node gets the same result.

After consensus, the rest of the code is deterministic: it rejects already-recorded candles, computes the color and the alert, and stores the reading.

---

## Methods

| Method | Type | Description |
|---|---|---|
| `constructor(green_level, red_level, alert_pressure, alert_move_bp)` | deploy | Recommended: `55, 45, 60, 150` |
| `update(symbol)` | write | Measure a pair. `symbol` must be uppercase, letters/digits, ending in `USDT` (e.g. `BTCUSDT`) |
| `set_levels(...)` | write, owner only | Change thresholds. Requires `0 ≤ red < green ≤ 100`, `51 ≤ alert_pressure ≤ 100`, `1 ≤ alert_move_bp ≤ 10000` |
| `get_reading(symbol)` | view | Full reading as a dict (`{}` if none) |
| `get_status(symbol)` | view | One-line summary, or `"SYMBOL: no data"` |
| `get_levels()` | view | Current thresholds and owner |

---

## How to try it

1. Open [GenLayer Studio](https://studio.genlayer.com) and load `market_pressure_oracle.py`.
2. Deploy with `55, 45, 60, 150`.
3. Call `update` with `BTCUSDT` and wait for **ACCEPTED**.
4. Call `get_status` / `get_reading` with `BTCUSDT`.
5. Check it yourself: open the BTC/USDT **1h** chart on Binance and compare the candle at `candle_open_time_ms`.

Tip: to test error cases without spending gas, tick **Simulation Mode** in Write Methods.

---

## Test results (GenLayer Studio, 17–19 Dec 2026)

| # | Test | Result |
|---|---|---|
| T4 | Deploy with `55, 45, 60, 150` | ✅ FINALIZED |
| T6 | `update BTCUSDT`, custom validator | ✅ ACCEPTED |
| T7–T8 | Reading checked by hand against Binance (open 45,607.24, close 45,564.43, vol 1,104.06, taker buy 652.25) | ✅ 59.07 % buy, −0.09 %, green, NONE: exact match |
| T9 | `update ETHUSDT`, stored separately | ✅ amber, +2.23 %, NONE |
| T10 | Same candle again | ✅ Rejected: `This candle (or a newer one) is already recorded` |
| T11 | `btcusdt`, `BTC`, `BTC-USDT` | ✅ Rejected (invalid symbol) |
| T12 | `set_levels` with green 50 < red 60 | ✅ Rejected (invalid levels) |
| T13 | `get_status SOLUSDT` (never measured) | ✅ `SOLUSDT: no data` |

**T6: update accepted by the validators**
![T6](capturas/t6-update-accepted.png)

**T7: reading**
![T7](capturas/t7-get-reading.png)

**T10: duplicate candle rejected.** The transaction is *ACCEPTED* because the validators **agreed on the result**, and the result was a rollback: nothing was stored.
![T10](capturas/t10-rollback.png)

**T13: unknown pair**
![T13](capturas/t13-no-data.png)

---

## Automated tests

`tests/test_market_pressure_oracle.py` has 19 tests that run in **direct mode** with [genlayer-test](https://docs.genlayer.com/api-references/genlayer-test): no Docker, no network, Binance answers are mocked. They cover colors and alerts, duplicate candles, bad symbols, invalid levels, owner-only access and the custom validator (honest leader, lying leader, stale candle, previous candle after an hour change, and an older candle that would hide an `AGGRESSIVE_DROP`).

```bash
python3 -m venv .venv && source .venv/bin/activate   # Python 3.12+
pip install genlayer-test
pytest tests/ -v
```

## Technical notes

- SDK: `py-genlayer` v0.4.0 (`Depends: py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0`).
- Uses `gl.storage.TreeMap` and `gl.vm.run_nondet_default`, as in GenLayer's official Studio test contracts for this version.
- Data source: `https://data-api.binance.vision/api/v3/klines` (public market data, no API key).
- Not financial advice. This is a learning project.

## Changelog

- **v2.1 (28 Dec 2026)**: review fix. Validators used to accept either of the two most recent closed candles ("hour-boundary tolerance"). With no stored reading, a leader could report the older candle (alert `NONE`) while the newest one required `AGGRESSIVE_DROP`, and validators would accept it. Validators now require an exact match with their own newest closed candle and reject any disagreement on the hour. New test: `test_validator_rejects_older_candle_that_hides_a_drop`.
- **v2.0 (20 Dec 2026)**: first release.

## Deployments

v2.1 (current code):

- GenLayer Studio (Studionet): [`0x4B83D15f7cd1cBc296974902129Ad8ED69E8c89a`](https://explorer-studio.genlayer.com/address/0x4B83D15f7cd1cBc296974902129Ad8ED69E8c89a) (deployed 28 Dec 2026, levels 55/45/60/150, deploy ACCEPTED with MAJORITY_AGREE)

v2.0 (before the review fix, kept for the test history above):

- GenLayer Studio (Studionet, where tests T4–T13 ran): [`0xCa86F78843ef19635e25218255f456c0d0078Adc`](https://explorer-studio.genlayer.com/address/0xCa86F78843ef19635e25218255f456c0d0078Adc)
- Genlayer Clarke Testnet: [`0xFAed535974790D3A971097F605ae1dc37C84ebb9`](https://scan.clarke.genlayer.com/address/0xFAed535974790D3A971097F605ae1dc37C84ebb9) (deployed 20 Dec 2026, levels 55/45/60/150)
  - First reading on Clarke (20 Dec 2026, BTCUSDT, candle 09:00 UTC): buy 48.31 %, change −0.24 %, amber, NONE. Checked against Binance (open 46,589.48, close 46,476.03, vol 407.35, taker buy 196.81): exact match.
