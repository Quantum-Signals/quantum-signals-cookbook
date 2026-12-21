# Developer Documentation

Technical guide to the code: system architecture, module map, trading algorithms (position sizing and order execution), and local development.

**Setup, configuration and running the bot:** see the [README](../README.md).

**QuantumSignals API client only:** see [quantumsignals-client.md](quantumsignals-client.md).

---

## Table of contents

1. [Introduction](#1-introduction)
2. [System architecture & data flow](#2-system-architecture--data-flow)
3. [Repository & module map](#3-repository--module-map)
4. [Trading algorithms](#4-trading-algorithms)
5. [Configuration & extensibility](#5-configuration--extensibility)
6. [Local development & testing](#6-local-development--testing)
7. [Maintenance, edge cases & future work](#7-maintenance-edge-cases--future-work)

---

## 1. Introduction

### What this bot does

A long-running Python process that:

1. Streams minute-level ML signals from QuantumSignals (SSE)
2. Applies the `momentum` strategy (pluggable via `app._STRATEGIES`)
3. Places orders through the selected broker (`TRADER_BROKER`: `simulated` by default, `alpaca`, `ironbeam`, or any installed broker plugin)
4. Follows each signal's published entry window and exit time
5. Flattens positions at session end and logs daily and run summaries

### Document map

| File | Audience |
|------|----------|
| [README.md](../README.md) | Set up, configure and run the bot |
| [architecture.md](architecture.md) (this file) | Code structure and trading logic |
| [brokers.md](brokers.md) | Broker plugin architecture; add your own broker |
| [quantumsignals-client.md](quantumsignals-client.md) | `quantumsignals-client` API usage |

### Tech stack

Python 3.12+, `uv` (workspace), `loguru`, `pydantic-settings`, `quantumsignals-client` (0.9.0 or later), `pytest`. Broker SDKs (`alpaca-py`, `requests`) are dependencies of their broker packages.

---

## 2. System architecture & data flow

### High-level flow

```mermaid
flowchart TB
    subgraph init ["Startup (main thread)"]
        Main["app.main"]
        Config["load_settings"]
        GW["create_broker → connect"]
        Strat["strategy.sync_positions"]
        Main --> Config --> GW --> Strat
    end

    subgraph threads ["Background thread"]
        QS["stream_signals_thread"]
        Q["signal_queue"]
        QS -->|"SSE signals"| Q
    end

    subgraph loop ["Main thread — intraday loop"]
        Drain["Drain queue → handle_signal"]
        Tick["strategy.tick (1 s)"]
        Report["report_once (after each trade, or every N min)"]
        EOD["EOD flatten → DAY SUMMARY"]
        Drain --> Tick --> Report --> EOD
    end

    Q --> Drain
    Strat --> Drain
```

### Initialization (`app.main`)

Order of operations in [`src/trader/app.py`](../src/trader/app.py):

| Step | Action |
|------|--------|
| 1 | `_setup_logging()` — stderr + first day log file |
| 2 | `load_settings()` — `.env` + env vars + optional `--execution-interval`; exits if `TRADER_ALLOWED_SYMBOLS` is empty |
| 3 | `create_broker(settings)` → `broker.connect()` |
| 4 | `_log_signal_catalog()` — QS signal catalog + subscriptions (best-effort) |
| 5 | `run_startup_access_checks()` — symbol routing, QS subscriptions, broker tradability and ETF-proxy warnings |
| 6 | Instantiate strategy from `app._STRATEGIES` |
| 7 | `PositionCloser.close_leftovers()` if `TRADER_CLOSE_ON_START` — close positions left by an earlier run |
| 8 | `SignalWindows.load()` + `warn_session_start()` if `TRADER_FOLLOW_SIGNAL_WINDOWS` — warn about entry windows that open before the session |
| 9 | `strategy.sync_positions()` — broker → strategy state |
| 10 | Start daemon thread `stream_signals_thread()` |
| 11 | Enter multi-day supervisor loop |

### Intraday event loop

`_run_trading_day()` polls roughly every 50 ms:

| Cadence | Call | Purpose |
|---------|------|---------|
| Continuous | Drain `signal_queue` → `strategy.handle_signal()` | React to QS signals |
| 1 s | `strategy.tick()` | Optional time-driven hooks (default no-op) |
| After each trade, or every `TRADER_ACCOUNT_INFO_INTERVAL_MINUTES` | `report_once(broker, perf, ctx)` | Account NLV, positions, bot PnL |
| Every minute | Signal window exits | Close instruments whose published exit time has passed |
| Session end | `datetime >= TRADER_SESSION_END_TIME` | Exit loop → EOD flatten |

### Threading model

**Important:** [`streaming.py`](../src/trader/streaming.py) runs QS I/O in a daemon thread and only enqueues signal objects. The **main thread** executes all broker / strategy calls — a broker SDK may require thread affinity (bound to the event loop of the thread that connected it).

```
QS stream thread  →  signal_queue  →  main thread (strategy + broker)
```

### Multi-day supervisor

When `TRADER_RUN_DAYS=0` (default), the process runs until Ctrl-C.

At startup, `main()` exits if `TRADER_ALLOWED_SYMBOLS` is empty, then (with
`TRADER_FOLLOW_SIGNAL_WINDOWS`) reads the signal windows and warns about any instrument whose
entry window opens before `TRADER_SESSION_START_TIME`, naming the start time to set
(`SignalWindows.warn_session_start()`; repeated at each session start). Then each day:

1. `_compute_next_session_window()` — next trading day `TRADER_SESSION_START_TIME` → `TRADER_SESSION_END_TIME`
2. If before start → `_sleep_until()` (discards off-hours signals from queue)
3. Pre-session `strategy.sync_positions()` again
4. `_run_trading_day()` until EOD
5. `PositionCloser.close_all()` if `TRADER_CLOSE_ON_EXIT`
6. `_log_day_summary()` → `perf.reset()` → `strategy.reset_for_new_day()`
7. Sleep until next weekday (weekends and US holidays skipped, see `market_calendar.py`); if not flat, try to close every 15 min

**Logs:** `logs/session_<YYYY-MM-DD>_<HH-MM-SS>.log` where `HH-MM-SS` is process start time. Same-day restart → second file.

### State ownership

| State | Owner | Notes |
|-------|-------|-------|
| Open positions | **Broker** | Source of truth; momentum re-fetches on every execution |
| Net qty, reserve, decisions | **Strategy** | In-memory cache; synced / reset per day |
| Closed-trade PnL, signal counts | **`PerformanceTracker`** | `perf.reset()` between days |
| Buffered signals | **`queue.Queue`** | Optional cap via `TRADER_SIGNAL_QUEUE_MAXSIZE` |

### Shutdown paths

| Event | Behavior |
|-------|----------|
| Invalid QS API key | Stream sets `stop_event`, process exits |
| Transient QS errors | Exponential backoff, at most `TRADER_MAX_STREAM_RETRIES` (5) retries, then stop |
| Ctrl-C, SIGTERM, SIGHUP | Flatten if `TRADER_CLOSE_ON_EXIT`, day summary, RUN SUMMARY |
| Unexpected exception | Flatten, log the traceback, exit non-zero |
| SIGKILL, power cut | Nothing; the next start flattens (`TRADER_CLOSE_ON_START`) |
| `TRADER_RUN_DAYS=N` | Exit after N completed EODs |

---

## 3. Repository & module map

### Tree

```
./                          # uv workspace root (the app, package name live-trader)
├── main.py                 # → trader.app:main
├── README.md               # Setup and configuration
├── docs/                   # This file, brokers.md, quantumsignals-client.md
├── pyproject.toml          # app deps + [tool.uv.workspace]
├── .env.example
├── Dockerfile / docker-compose.yml
├── src/trader/             # the app package
│   ├── app.py              # Orchestration, session supervisor, EOD
│   ├── closing.py          # PositionCloser (closing until flat), StopGuard
│   ├── config.py           # app Settings (orchestration), multipliers
│   ├── access_control.py   # startup QS + broker entitlement checks
│   ├── signal_windows.py   # published entry windows and exit times
│   ├── etf_rules.py        # what to do when a broker trades a futures signal through an ETF
│   ├── market_calendar.py  # US market holidays and half days
│   ├── models.py           # Signal enum, PerformanceTracker
│   ├── streaming.py        # QS SSE → queue
│   ├── reporting.py        # report_once snapshots
│   ├── brokers/            # create_broker discovery only (no concrete brokers)
│   ├── schedule.py         # TRADER_SCHEDULE parsing, exit split
│   └── strategy/           # momentum, schedule
├── src/symbols/            # qs-trader-symbols: QS catalog, alias normalization, broker maps
│   └── tests/              #   catalog tests
├── src/brokers/            # broker packages (uv workspace members)
│   ├── core/               # qs-trader-broker-core: BrokerBase, OrderResult, SimulatedBroker
│   │   └── tests/          #   package's own tests (SimulatedBroker)
│   ├── alpaca/             # qs-trader-broker-alpaca (deps: alpaca-py)
│   └── ironbeam/           # qs-trader-broker-ironbeam (REST v3 via requests)
├── tests/                  # app-level tests
└── scripts/                # manual smoke tests (see scripts/README.md)
```

### Layer responsibilities

| Layer | Files | Key entry points |
|-------|-------|------------------|
| Entry | `main.py` | `main()` |
| Orchestration | `app.py` | `main`, `_run_trading_day`, `_sleep_until` |
| Closing | `closing.py` | `PositionCloser`, `StopGuard` |
| Config | `config.py` | `Settings`, `load_settings` |
| Schedule | `signal_windows.py`, `market_calendar.py` | `SignalWindows`, `is_holiday`, `early_close` |
| Access | `access_control.py`, `etf_rules.py` | `run_startup_access_checks`, `rule_for` |
| Symbols | `src/symbols/` (`qs_trader_symbols`) | `canonicalize`, `parse_allowed_symbols`, broker map helpers |
| Ingestion | `streaming.py` | `stream_signals_thread` |
| Execution | `trader/brokers/` (discovery) + `src/brokers/*` (packages) | `create_broker`, `BrokerBase` implementations |
| Logic | `strategy/*`, `schedule.py` | `MomentumStrategy`, `ScheduleStrategy` |
| Metrics | `models.py`, `reporting.py` | `PerformanceTracker`, `report_once` |

### Brokers (separate workspace packages)

Brokers are plugins: separate uv workspace packages under `src/brokers/`, each
owning its SDK and registered via a `qs_trader_brokers` entry point that
`create_broker` discovers at runtime. Full architecture, the `BrokerBase`
interface, and a step-by-step guide to adding a broker are in
**[brokers.md](brokers.md)**.

Broker-specific quirks worth knowing here:

| Class | Notes |
|-------|-------|
| `AlpacaBroker` | Contract = ticker string; equities/ETFs only (futures rejected); HTTP timeouts on `requests.Session` |
| `IronbeamBroker` | Contract = `IronbeamContract(exch_sym="XCME:MES.Z26", root="MES")`. Contract month = the listed contract with the most open interest among those more than `IRONBEAM_ROLL_DAYS` from expiry (`securityDefinitions` + `quotes`), cached per day; a held contract is traded until flat. Other held months of a product are reported and closed under their own symbol (`XCME:MES.H27`). A failed lookup is tried again at the next signal. Whole contracts, netting account, `FAST_ORDER` MARKET/DAY, fill polled via `GET /order/{id}`. Working orders are cancelled in batches of 20 (`/order/cancel`) and confirmed against `/order/updates`. Never calls `/auth/logout` (it revokes every session of the login) |
| `SimulatedBroker` | Jittered seed prices (`SIM_PRICE_JITTER`, `0` = deterministic); no external broker |

### Strategies (`src/trader/strategy/`)

| Class | File | Role |
|-------|------|------|
| `StrategyBase` | `base.py` | `handle_signal`, optional `tick`, `sync_positions`, `reset_for_new_day`; `manages_exits` |
| `MomentumStrategy` | `momentum.py` | Interval-based sized slices |
| `ScheduleStrategy` | `schedule.py` | Trades the quantity listed at each time in `TRADER_SCHEDULE`; `tick()` closes each instrument over 5 minutes from its `exit=` time (`trader.schedule.exit_split`). Sets `manages_exits` |

Register new strategies in `app._STRATEGIES`.

### Helper scripts

| Script | Purpose |
|--------|---------|
| `scripts/smoke_qs_connection.py` | Validate API key; print signal stream |
| `scripts/smoke_ironbeam.py` | Read-only Ironbeam login, contract, quote and account check |
| `scripts/smoke_multiday_supervisor.py` | Offline multi-day supervisor (stubbed QS, sim clock) |

---

## 4. Trading algorithms

### 4.1 Signal model

QuantumSignals emits objects consumed by `handle_signal(signal)`.

**Direction** (aligned with [`models.Signal`](../src/trader/models.py)):

| Value | Enum | Meaning |
|-------|------|---------|
| `0` | `DOWN` | Bearish / sell slice |
| `1` | `STABLE` | Hold (strategy-specific) |
| `2` | `UP` | Bullish / buy slice |

**Null signals:** `signal.is_null_signal()` → logged and skipped.

**Symbol mapping** (QS signal → tradable instrument):

| Canonical key | Aliases | Alpaca (ETF) | Ironbeam root (full / micro) |
|---------------|---------|--------------|------------------------------|
| `ES` | `S&P500`, `SPY`, `MES` | SPY | ES / MES |
| `NQ` | `Nasdaq100`, `QQQ`, `MNQ` | QQQ | NQ / MNQ |
| `YM` | `Dow30`, `Dow Jones`, `DIA`, `MYM` | DIA | YM / MYM |
| `RTY` | `Russell2000`, `Russell 2000`, `IWM`, `M2K` | IWM | RTY / M2K |
| `CL` | `Crude Oil`, `USO`, `MCL` | USO | CL / MCL |
| `GC` | `Gold`, `GLD`, `MGC` | GLD | GC / MGC |
| `SI` | `Silver`, `SLV`, `SIL` | SLV | SI / SIL |
| `NG` | `Natural Gas`, `Gas`, `UNG` | UNG | NG / none |
| `6E` | `EUR_USD`, `EURUSD`, `Euro`, `FXE`, `M6E` | FXE | 6E / M6E |
| `6J` | `JPY_USD`, `YEN_USD`, `Yen`, `FXY`, `MJY` | FXY | 6J / MJY |
| `6B` | `GBP_USD`, `GBPUSD`, `British Pound`, `FXB`, `M6B` | FXB | 6B / M6B |
| `6A` | `AUD_USD`, `AUDUSD`, `Australian Dollar`, `FXA`, `M6A` | FXA | 6A / M6A |
| `AAPL` | | AAPL | none |

Defined in `qs_trader_symbols`. Each broker builds its tradable map from that catalog (see [brokers.md § Symbol maps](brokers.md#symbol-maps)).

Ironbeam (`TRADER_BROKER=ironbeam`) trades the futures themselves, in the size named in `TRADER_ALLOWED_SYMBOLS`: `MES`, `MNQ`, `MYM`, `M2K`, `MCL`, `MGC`, `SIL`, `M6E`, `MJY`, `M6B`, `M6A` trade micros; `ES`, `NQ`, `YM`, `RTY`, `CL`, `GC`, `SI`, `NG`, `6E`, `6J`, `6B`, `6A` and other names trade full-size roots. Positions are keyed by root, so `contract_multipliers` (MES = 5, MCL = 100, 6E = 125,000, …) apply directly. AAPL has no futures root and is skipped.

Set `TRADER_ALLOWED_SYMBOLS` using **any alias** for an instrument (`ES`, `SPY`, or `S&P500` all select the same product). It is required: `app.main()` exits when it is empty, so instruments added to the catalog are never traded unless named.

**ETF-proxy rules** (`etf_rules.py`). A broker that trades the future itself (Ironbeam) trades every signal
normally. When a broker trades a signal through an ETF (Alpaca, simulated; `BrokerBase.instrument_kind()`
returns `"etf"`), the rule for that (signal, ETF) pair in `RULES` applies; a pair not listed is allowed:

| Signal → ETF | Action | Why |
|---|---|---|
| `NG` → UNG | `warn` (startup) | UNG's spread is bigger than the NG signal's average edge |
| `CL` → USO | `skip_on_mismatch` | No trades on the days USO already holds the next contract month and the signal does not (worked out from the two roll schedules) |
| `6E` → FXE, `6J` → FXY, `6B` → FXB, `6A` → FXA | `skip` (warns at startup) | The FX signals enter around 02:30–04:05 New York time, when the ETFs' market is closed; orders would wait for the 09:30 open |

**Currency trading hours.** The FX signals enter between about 02:30 and 04:05 New York time and exit at 14:55.
To trade them on Ironbeam, set `TRADER_SESSION_START_TIME=02:00`; other instruments still trade only inside
their own windows.

---

### 4.2 `momentum` — position sizing & execution

Default strategy (`TRADER_STRATEGY=momentum`). Implements incremental position building on a fixed time grid.

#### Position sizing formula

From `_compute_order_qty()` in [`momentum.py`](../src/trader/strategy/momentum.py):

```
TRADING_MINUTES_PER_DAY = 390                    # 6.5h US equity session
executions_per_day      = 390 // interval_minutes
qty_per_slice           = target_daily_notional_per_symbol / (executions_per_day × price)
```

**Budget split:**

By default, capital is split equally across active symbols:

```
target_daily_notional_per_symbol = TRADER_DAILY_START_CAPITAL / n_active_symbols
```

- `n_active_symbols` = count of canonical instruments from `trading_targets()` (minimum 1). `TRADER_ALLOWED_SYMBOLS` is never empty for the bot (it refuses to start).
- Example: `$100,000` capital, `TRADER_ALLOWED_SYMBOLS=ES,NQ` → **$50,000 notional per symbol per day**

**Weighted allocation (optional):**

Use `TRADER_SYMBOL_CAPITAL` to override equal split with explicit per-symbol budgets:

```env
TRADER_SYMBOL_CAPITAL=ES:60000,NQ:40000
```

- Symbols with explicit config use that exact amount
- **Symbols not listed get equal share of the remaining capital** after explicit allocations
- Any alias works: `SPY:60000` normalizes to canonical `ES`

**Example (partial configuration):**

```env
TRADER_DAILY_START_CAPITAL=150000
TRADER_ALLOWED_SYMBOLS=RTY,YM,ES
TRADER_SYMBOL_CAPITAL=RTY:100000
```

| Symbol | Allocation | Calculation |
|--------|------------|-------------|
| RTY | $100,000 | explicit |
| YM | $25,000 | ($150k - $100k) ÷ 2 |
| ES | $25,000 | ($150k - $100k) ÷ 2 |
| **Total** | $150,000 | equals `TRADER_DAILY_START_CAPITAL` |

**Startup warnings:**

The strategy logs warnings if:
- A symbol in `TRADER_SYMBOL_CAPITAL` is not in `TRADER_ALLOWED_SYMBOLS` → allocation ignored
- Sum of explicit allocations exceeds `TRADER_DAILY_START_CAPITAL` → unconfigured symbols get $0

**Broker rounding:**

| Broker | `use_fractional` (`BrokerBase.supports_fractional`) | Order qty |
|--------|------------------|-----------|
| Alpaca, Simulated | `true` | `round(raw, 4)` shares |
| Ironbeam and other whole-unit brokers | `false` | `max(1, round(raw))` whole shares or contracts |

Doubling `TRADER_EXECUTION_INTERVAL_MINUTES` halves `executions_per_day` and **doubles** `qty_per_slice`, keeping approximate daily notional stable.

#### Worked example (equal split)

| Input | Value |
|-------|-------|
| `TRADER_DAILY_START_CAPITAL` | $100,000 |
| Active symbols | ES, NQ (2) |
| `TRADER_EXECUTION_INTERVAL_MINUTES` | 5 |
| `executions_per_day` | 390 / 5 = **78** |
| Per-symbol budget | $50,000 (equal split) |
| SPY price | $545 |

```
qty_per_slice = 50_000 / (78 × 545) ≈ 1.1776 shares  (Alpaca)
```

On a whole-share broker the same inputs yield `max(1, round(1.1776)) = 1` share per slice.

#### Worked example (weighted allocation)

| Input | Value |
|-------|-------|
| `TRADER_SYMBOL_CAPITAL` | `RTY:1500000,YM:500000` |
| Active symbols | RTY → IWM, YM → DIA |
| `TRADER_EXECUTION_INTERVAL_MINUTES` | 5 |
| `executions_per_day` | 390 / 5 = **78** |
| IWM price | $220 |
| DIA price | $420 |

```
RTY (IWM): qty_per_slice = 1,500,000 / (78 × 220) ≈ 87.4 shares
YM  (DIA): qty_per_slice =   500,000 / (78 × 420) ≈ 15.3 shares
```

The 3:1 capital ratio produces ~6× more IWM shares (due to lower price).

#### Per-interval behavior (`handle_signal`)

1. Filter: null signal, `TRADER_ALLOWED_SYMBOLS` / `is_symbol_allowed()`, unknown names only as passthrough
2. **Signal window:** outside the instrument's published entry window (`SignalWindows.allows()`), nothing is traded
3. **ETF rule:** `_etf_skip_day()` skips the signal when its ETF rule says so for that New York date (`skip`, or a `skip_on_mismatch` day)
4. **Interval gate:** at most one execution per symbol per `TRADER_EXECUTION_INTERVAL_MINUTES`, comparing the **signal's UTC timestamp** (floored to whole seconds) against `_last_exec_time` — not wall-clock arrival time. This keeps ES and NQ aligned when they share the same QS bar timestamp.
5. **Smoothing** (`TRADER_SMOOTHING_PERCENT` > 0): every signal that passed steps 1–3 since the last decision is kept in `_recent_signals`. At the decision, `_smoothed_signal()` sums them (UP +1, STABLE 0, DOWN −1); the direction is the sign of the sum if at least X% of the signals agree with it, otherwise STABLE. With 0 (default) the current signal decides. The list is cleared at each decision and each new day.
6. **STABLE:** no order; timer still updated
7. **UP / DOWN:** call `_execute()`

#### Broker-reconciled execution (`_execute`)

Each UP/DOWN tick re-reads the **broker position** (source of truth) and plans orders to reach a feasible target:

```
current, avail_close, avg_entry = _broker_state(broker, etf_symbol)
slice_qty = _compute_order_qty(...)
signed_slice = ±slice_qty  (UP / DOWN)
ideal = current + reserve + signed_slice
target, new_reserve = _snap_target(ideal, use_fractional)
legs = _plan_legs(current, target, avail_close, use_fractional)
```

**Feasible target** (`_snap_target`):

| Case | Alpaca (fractional) | Whole-share broker |
|------|--------|------|
| `ideal >= 0` | Hold fractional long exactly | `round(ideal)` whole shares |
| `ideal < 0` | `round(ideal)` whole-share short; remainder → `_position_reserve` | `round(ideal)` whole shares |

**Invariant:** `ideal = broker_position + reserve` (reserve = 0 while ideal is non-negative on Alpaca).

Alpaca rejects **fractional short** positions (error 42210000). The reserve accumulates sub-share short intent until `round()` crosses an integer boundary.

**Order legs** (`_plan_legs`): at most two legs — **close** the opposite side, then **open** the new side — because Alpaca requires separate close/open orders when crossing through flat. Close legs are capped to `qty_available` at the broker. After a close leg, `_wait_opposite_cleared()` polls until the opposite side is gone before emitting an open leg.

If a leg fails, the remainder of the slice is dropped; the next interval re-plans from fresh broker state (self-healing after partial fills, manual trades, or restarts).

```mermaid
flowchart LR
    Signal["QS UP or DOWN"] --> Gate["Interval gate (signal ts)"]
    Gate --> BrokerRead["_broker_state"]
    BrokerRead --> Slice["Compute slice_qty"]
    Slice --> Ideal["ideal = current + reserve + slice"]
    Ideal --> Snap["_snap_target"]
    Snap --> Legs["_plan_legs (close → open)"]
    Legs --> Orders["place_order per leg"]
    Orders --> Settle["_settle (PnL + cache)"]
```

#### Position sync & daily reset

**`sync_positions()`** (startup + pre-session):

- Debounced to once per 5 seconds (`_last_sync_time`)
- Retries broker fetch up to 3 times on network errors
- Clears `_net_qty`, `_total_cost`, `_position_reserve` only **after** a successful fetch
- Reads `broker.get_positions_for_sync()`; maps ETF ticker back to QS symbol (`SPY` → `ES`, `QQQ` → `NQ`)
- Ignores sub-lot dust shorts (≤ `_DUST_QTY`) when syncing
- Preserves `_last_exec_time` cooldown timers across syncs

**`reset_for_new_day()`** (after EOD flatten in `app.py`):

- Clears all per-symbol accumulators and interval timers

#### PnL tracking (momentum)

Realized PnL on **closes** (position crosses zero or flips sign) is recorded in `PerformanceTracker` inside `_settle()` after each execution tick. Open exposure is not marked-to-market in the bot tracker until flat.

---

### 4.3 App-level risk actions

**EOD / shutdown flatten** — `PositionCloser` in `closing.py`:

- `signal_windows.py`: entry windows gate `MomentumStrategy.handle_signal()`; `PositionCloser.close_instruments()` closes one instrument at its published exit time
- Iterates broker positions (not strategy dict)
- Market order to flat; PnL uses `contract_multipliers` from settings
- Counts a position as closed, and records it in `PerformanceTracker`, only once the broker stops reporting it
- Cancels working orders first (`cancel_working_orders()`), so nothing fills after the close
- Retries a close when the broker sets `last_order_not_placed`; an order that may still fill is resent only after the broker confirms no order is working
- `PositionCloser.close()` repeats this until the broker reports flat twice in a row
- Reports anything still open; a repeated Ctrl-C does not interrupt it (five more force quit)

Realized PnL is tracked in `PerformanceTracker` (`record_close()` on strategy closes and EOD flatten).

---

## 5. Configuration & extensibility

Full reference of settings, brokers and symbols: [README.md § Configuration reference](../README.md#configuration-reference).

### Environment variables (algorithm impact)

| Variable | Effect |
|----------|--------|
| `TRADER_STRATEGY` | Strategy name (`momentum` or `schedule`) |
| `TRADER_SCHEDULE` | `schedule` only: slots and exit time per instrument, e.g. `MCL 10:45=2 10:50 exit=14:25; MES 09:45` |
| `TRADER_DAILY_START_CAPITAL` | Daily notional budget, split across symbols for order sizing (default 1,000,000) |
| `TRADER_SYMBOL_CAPITAL` | Per-symbol capital allocation (e.g. `ES:60000,NQ:40000`); overrides equal split |
| `TRADER_EXECUTION_INTERVAL_MINUTES` | Execution gate (one trade per symbol per interval) |
| `TRADER_SMOOTHING_PERCENT` | `0` = decide on the current signal; `X` = decide on the sum of signals since the last decision, only if X% agree |
| `TRADER_ALLOWED_SYMBOLS` | Required. Filters QS symbols (any alias: `ES`, `SPY`, `S&P500`); the name also picks the Ironbeam contract size. Under Docker Compose, `ALPACA_ALLOWED_SYMBOLS` / `IRONBEAM_ALLOWED_SYMBOLS` replace it for that bot |
| `TRADER_BROKER` | Selects the broker (`simulated` = no real orders, the default); drives fractional vs whole-share sizing |
| `ALPACA_PAPER` | Paper vs live account when `TRADER_BROKER=alpaca` |
| `TRADER_FOLLOW_SIGNAL_WINDOWS` | Gates entries to each signal's published window and closes at its exit time |
| `TRADER_SESSION_START_TIME` | Signals before it are discarded; set `02:00` for the FX signals (the bot warns when a window opens earlier) |

### Paper vs live (summary)

Two layers: `TRADER_BROKER` (`simulated`, which places no orders, or a broker such as `alpaca`), then the account the broker trades: `ALPACA_PAPER` on Alpaca, the API key and host on Ironbeam. See [README.md § Brokers](../README.md#brokers).

### Symbol maps & code-only settings

Each broker owns its own symbol map (QS symbol → broker-native contract) as a
class attribute — see [brokers.md § Symbol maps](brokers.md#symbol-maps). The
one broker-neutral map that stays in the app is `contract_multipliers`
(`config.py`, `_DEFAULT_CONTRACT_MULTIPLIERS`) — the futures point-values used
for EOD-flatten PnL.

### Adding a strategy

1. Subclass `StrategyBase` in `src/trader/strategy/`
2. Implement `handle_signal`; override `tick`, `sync_positions`, `reset_for_new_day` as needed
3. Register in `app._STRATEGIES` dict
4. Add tests with `FakeSignal` pattern from `tests/test_strategy.py`

### Adding a broker

See **[brokers.md § Adding a broker](brokers.md#adding-a-broker)**.

---

## 6. Local development & testing

### Install and run

```bash
uv sync
cp .env.example .env   # set QUANTUMSIGNALS_API_KEY at minimum

# Pass the file with --env-file: TRADER_* settings are also read from .env by the
# app, but broker settings (ALPACA_*, IRONBEAM_*, SIM_*) only from the environment.
uv run --env-file .env live-trader

# CLI override
uv run --env-file .env live-trader --execution-interval 10
```

See the [README](../README.md) for broker setup and Docker.

### Automated tests

```bash
uv sync --group dev
uv run pytest -v
```

| File | Covers |
|------|--------|
| `tests/test_models.py` | `PerformanceTracker` |
| `tests/test_reporting.py` | Account panel and daily summary |
| `tests/test_access_control.py` | Startup QS entitlement and ETF-proxy warnings |
| `tests/test_etf_rules.py` | ETF-proxy rules (USO roll days, FX skip) |
| `src/brokers/core/tests/test_simulated_broker.py` | `SimulatedBroker` (co-located with the core broker package) |
| `tests/test_signal_windows.py` | Published entry and exit times, session-start warnings |
| `tests/test_shutdown.py` | Closing on every stop path, until flat; no start without symbols |
| `tests/test_market_calendar.py` | US holidays and half days |
| `tests/test_strategy.py` | `MomentumStrategy` + `FakeSignal` |
| `tests/test_schedule.py` | `TRADER_SCHEDULE` parsing, exit split, `ScheduleStrategy` entries and exits |
| `src/symbols/tests/test_catalog.py` | QS symbol catalog |
| `src/brokers/ironbeam/tests/test_ironbeam_broker.py` | `IronbeamBroker` against a fake Ironbeam REST session |
| `src/brokers/alpaca/tests/test_alpaca_broker.py` | `AlpacaBroker` symbol map and instrument kind |

The tests use no live broker and no QuantumSignals API.

### Manual smoke tests

```bash
uv run python scripts/smoke_qs_connection.py
uv run python scripts/smoke_ironbeam.py
uv run python scripts/smoke_multiday_supervisor.py --days 3
```

`smoke_multiday_supervisor.py` stubs the QS thread and accelerates wall clock to verify multi-day logs and `TRADER_RUN_DAYS` exit in seconds.

---

## 7. Maintenance, edge cases & future work

### Edge cases

| Topic | Detail |
|-------|--------|
| QS disconnects | Exponential backoff; fatal after 5 retries |
| QS symbol formats | Futures roots (`ES`/`NQ`), full names (`S&P500`/`Nasdaq100`), ETF tickers (`SPY`/`QQQ`), and other catalog aliases |
| Interval gate | Momentum uses signal timestamp, not arrival time — sub-second QS timestamps are floored |
| Broker drift | Momentum re-reads broker every execution; strategy cache is advisory only |
| Holidays | US market holidays and half days are built in (`market_calendar.py`); one-off closures are not detected |
| Alpaca fractional shorts | Momentum reserve + close/open legs; do not remove without regression tests |
| Alpaca hung HTTP | Default timeouts in `AlpacaBroker` |
| Broker thread affinity | Never call broker from QS thread |
| Position drift | Pre-session `sync_positions()` — broker is truth |
| `TRADER_SESSION_END_TIME` | Default **15:55** ET — flatten before 16:00 auction |
| Signal queue full | Set `TRADER_SIGNAL_QUEUE_MAXSIZE` or speed up strategy |

### Recommended enhancements

- Health metric (last signal timestamp / stream alive)
- Structured metrics (Prometheus, CloudWatch)

---

## Quick reference — key code paths

| Question | Where to look |
|----------|----------------|
| How is order qty computed? | `momentum._compute_order_qty`, `_execute` |
| Why fractional reserve? | `MomentumStrategy.__init__` docstring; `_snap_target` |
| How are close/open legs planned? | `momentum._plan_legs`, `_broker_state` |
| When is EOD flatten? | `app._run_trading_day`, `PositionCloser` |
| How are signals ingested? | `streaming.stream_signals_thread` |
| Broker selection? | `brokers.create_broker` |
| QS symbol catalog? | `qs_trader_symbols` |
| QS client usage? | [quantumsignals-client.md](quantumsignals-client.md) |
