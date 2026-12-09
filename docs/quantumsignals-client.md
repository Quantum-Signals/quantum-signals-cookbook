# QuantumSignals Python Client

How to use the QuantumSignals API directly with the official Python client, `quantumsignals-client` (version 0.9.0 or later).

You do not need this to run the bot: it reads the signal stream for you. See the [README](../README.md) to run the bot and [architecture.md](architecture.md) for how signals become orders.

---

## Prerequisites

- Python 3.12 or later (required by this repository)
- A QuantumSignals API key from [quantumsignals.ai](https://quantumsignals.ai) or your administrator

## Installation

```bash
pip install quantumsignals-client
# or in this repo:
uv sync
```

---

## Step 1: Authenticate

The client uses API key authentication:

```python
from quantumsignals.client import Client

client = Client(api_key="qsk_your_api_key_here")
```

Avoid writing the key in code: read it from the environment instead (the bot uses the same variable):

```python
import os
from quantumsignals.client import Client

client = Client(api_key=os.environ["QUANTUMSIGNALS_API_KEY"])
```

---

## Step 2: Browse the Signal Catalog

Commerce signals are identified by a **signal_id** slug (e.g. `5min_sp500`). The catalog describes each signal's metadata, including the symbol name emitted on the stream.

```python
catalog = client.get_signal_catalog()
subscriptions = client.get_subscriptions()
subscribed_ids = {sub.signal_id for sub in subscriptions}

for signal_id, meta in catalog.items():
    sym = meta.model_output_symbol or "?"
    sub = "subscribed" if signal_id in subscribed_ids else "not subscribed"
    print(f"{signal_id}: {sym} ({sub})")
```

Use `model_output_symbol` to see which symbol names your signals emit — important for setting `TRADER_ALLOWED_SYMBOLS` in the live trader.

---

## Step 3: Stream Trading Signals

The live stream uses the v3 signals endpoint. By default you receive every signal your API key is entitled to; pass `signals=[...]` to filter by signal_id slug.

```python
for signal in client.stream_signals():
    print(f"{signal.symbol}: {signal.signal}")  # 0=down, 1=stable, 2=up

    if signal.signal == 2:
        print(f"  → BUY signal for {signal.symbol}")
    elif signal.signal == 0:
        print(f"  → SELL signal for {signal.symbol}")
```

Filter to specific signals:

```python
for signal in client.stream_signals(signals=["5min_sp500", "5min_nq"]):
    print(f"{signal.signal_id} {signal.symbol}: {signal.signal}")
```

The client handles SSE parsing, reconnection, and connection management.

Each signal object includes at minimum:

| Field | Description |
|---|---|
| `signal_id` | Commerce slug for this signal (e.g. `5min_sp500`) |
| `symbol` | Instrument name (see [Symbol names](#symbol-names) below) |
| `signal` | `0` = DOWN, `1` = STABLE, `2` = UP |
| `signal_time_utc` | UTC timestamp for the signal bar |
| `model` | Model that produced the signal |
| `is_null_signal()` | Returns `True` for heartbeat / non-actionable events |

---

## Pull Recent Signals

For one-off reads instead of a live stream:

```python
recent = client.get_recent_signals(signals=["5min_sp500"], last=10)
for signal in recent.signals:
    print(signal.signal_time_utc, signal.symbol, signal.signal)
```

---

## Symbol names

QuantumSignals may use several names for the same instrument:

| Format | Examples |
|---|---|
| Futures roots | `ES`, `NQ` |
| Full index names | `S&P500`, `Nasdaq100` |
| ETF tickers | `SPY`, `QQQ` |

All of these refer to the same instrument, so any of them works in the bot's
`TRADER_ALLOWED_SYMBOLS`. On Ironbeam the name also chooses the contract size;
see the [README](../README.md#symbols) for the full list.

---

## Step 4: Fetch Backtest Results

Backtests are keyed by **signal_id**:

```python
signal_id = "5min_sp500"

metadata = client.get_backtest_metadata(signal_id=signal_id)
print(f"Data available: {metadata['min_date']} to {metadata['max_date']}")
print(f"Total rows: {metadata['row_count']}")

results = client.get_historical_predictions(
    signal_id=signal_id,
    format="json",
    page=1,
    page_size=100,
)

for row in results["data"]:
    print(f"Time: {row['signal_time_utc']}, Prediction: {row['prediction']}, Label: {row['label']}")

daily = client.get_daily_backtests(
    signal_id=signal_id,
    format="json",
)

for day in daily["data"]:
    print(f"Date: {day['accuracy_date']}, Accuracy: {day['accuracy_pct']:.1f}%")
```

---

## Complete Example

```python
from quantumsignals.client import Client, APIError

client = Client(api_key="qsk_your_api_key_here")

try:
    catalog = client.get_signal_catalog()
    subscriptions = client.get_subscriptions()
    print(f"Signal catalog: {len(catalog)} visible, {len(subscriptions)} subscribed")
    for signal_id, meta in catalog.items():
        print(f"  - {signal_id}: {meta.model_output_symbol}")

    print("\nStreaming signals (Ctrl+C to stop)...")
    for signal in client.stream_signals():
        print(f"{signal.signal_time_utc} | {signal.signal_id} | {signal.symbol}: {signal.signal}")

        if signal.is_null_signal():
            continue
        if signal.signal == 2:
            print(f"  → Executing BUY for {signal.symbol}")
        elif signal.signal == 0:
            print(f"  → Executing SELL for {signal.symbol}")

except APIError as e:
    print(f"API error: {e}")
except KeyboardInterrupt:
    print("\nStopped by user")
finally:
    client.close()
```

### Context manager (recommended)

```python
from quantumsignals.client import Client

with Client(api_key="qsk_your_api_key_here") as client:
    catalog = client.get_signal_catalog()
    print(f"Found {len(catalog)} signals")

    for signal in client.stream_signals():
        print(signal.symbol, signal.signal)
# The client is closed here
```

---

## Advanced: Direct HTTP Integration

The examples below call the HTTP API directly with `httpx` (`pip install httpx`), which shows the requests to make from any language. In Python, prefer the client: it handles authentication, stream parsing, reconnection and errors.

### Signal catalog

```python
import httpx

API_KEY = "your-api-key-here"
BASE_URL = "https://api.quantumsignals.ai"

async def get_signal_catalog():
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{BASE_URL}/v3/commerce/catalog",
            headers={"x-api-key": API_KEY},
        )
        response.raise_for_status()
        return response.json()
```

### Streaming signals

```python
import httpx
import json

async def stream_signals():
    async with httpx.AsyncClient() as client:
        async with client.stream(
            "GET",
            f"{BASE_URL}/v3/signals",
            headers={"x-api-key": API_KEY},
            timeout=None,
        ) as response:
            response.raise_for_status()

            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    signal_data = line[5:].strip()
                    signal = json.loads(signal_data)
                    print(f"Signal: {signal}")
```

### Backtest endpoints

```python
async def get_historical_predictions(signal_id: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{BASE_URL}/v3/backtest/historical_minute_predictions",
            params={
                "signal_id": signal_id,
                "format": "json",
                "page": 1,
                "page_size": 100,
            },
            headers={"x-api-key": API_KEY},
        )
        response.raise_for_status()
        return response.json()

import asyncio

predictions = asyncio.run(get_historical_predictions("5min_sp500"))
```

---

## Smoke test in this repo

```bash
uv run python scripts/smoke_qs_connection.py
```

Validates your API key, prints the signal catalog, and streams live signals. It places no orders.
