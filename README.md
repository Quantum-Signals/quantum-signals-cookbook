# QuantumSignals Live Trader

A trading bot that receives real-time signals from [QuantumSignals](https://quantumsignals.ai) and places
orders through a broker of your choice. It ships with three brokers:

- **Simulated**: places no orders and uses made-up prices. Use it to try the bot safely.
- **Alpaca**: trades US stocks and ETFs (paper or live account).
- **Ironbeam**: trades CME Group futures.

You can add your own broker without changing the bot itself; see [docs/brokers.md](docs/brokers.md).

> **Disclaimer.** This project is provided as example code, without warranty of any kind. It is not investment
> advice. Trading carries a risk of loss. With a live account, the bot places real orders with real money.
> Test with the simulated broker and a paper or demo account first, and review the code before you trust it
> with capital.

## Contents

- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Quick start with Docker](#quick-start-with-docker)
- [Running without Docker](#running-without-docker)
- [Deployment](#deployment)
- [Brokers](#brokers)
- [Symbols](#symbols)
- [The momentum strategy](#the-momentum-strategy)
- [The schedule strategy](#the-schedule-strategy)
- [The trading day](#the-trading-day)
- [Logs](#logs)
- [Configuration reference](#configuration-reference)
- [Further documentation](#further-documentation)

## How it works

1. The bot connects to the QuantumSignals stream. Each signal says, for one instrument, whether the model
   expects the price to go up, go down or stay stable.
2. For each instrument you allow, the bot trades at most once per interval (5 minutes by default). An "up"
   signal buys a slice, a "down" signal sells a slice, and "stable" holds.
3. Each signal publishes a time window in which it may be traded and a time at which to exit. The bot follows
   them.
4. At the end of the trading day (15:55 New York by default) the bot closes every position, writes a daily
   summary and waits for the next trading day.

## Requirements

- A QuantumSignals API key, from [quantumsignals.ai](https://quantumsignals.ai).
- [Docker](https://docs.docker.com/get-docker/), or Python 3.12+ with [uv](https://docs.astral.sh/uv/) to
  run without Docker.
- For Alpaca: an [Alpaca](https://alpaca.markets) account and its API keys.
- For Ironbeam: an [Ironbeam](https://www.ironbeam.com) account with API access (API key, trader ID and
  password).

## Quick start with Docker

Each bot trades one broker account and runs as its own Docker Compose service: `simulated`, `alpaca` or
`ironbeam`. All settings are environment variables. Set them in a `.env` file, or in your shell environment,
for example by running Compose under a secrets manager such as Infisical. The commands below assume `.env`;
with a secrets manager, run them under its wrapper.

**1. Provide the settings.** Copy the example and set your QuantumSignals API key:

```bash
cp .env.example .env
```

The minimum is:

```env
QUANTUMSIGNALS_API_KEY=your_qs_api_key_here
TRADER_ALLOWED_SYMBOLS=ES,NQ
```

Under Docker Compose you don't set `TRADER_BROKER`: the service you start chooses the broker.

`.env` holds your keys. It is listed in `.gitignore`; never commit it.

**2. Start a bot**, with the simulated broker first, so no order reaches a real account:

```bash
docker compose --profile simulated up
```

The bot runs in the foreground and prints its log. Add `-d` to run it in the background. For Alpaca or
Ironbeam, set that broker's variables (see [Brokers](#brokers)) and use `--profile alpaca` or
`--profile ironbeam`. To run several bots, see [Deployment](#deployment).

**3. Follow the log** (when running in the background):

```bash
docker compose logs -f simulated
```

The same log is also written to `logs/simulated/`; see [Logs](#logs).

**4. Stop the bot:**

```bash
docker compose stop simulated
```

When the bot stops, it cancels its working orders and closes **every position in the account**, including
positions it did not open. Set `TRADER_CLOSE_ON_EXIT=false` to turn this off. See
[The trading day](#the-trading-day).

## Running without Docker

Install the dependencies once:

```bash
uv sync
```

Then start the bot, passing your settings file:

```bash
uv run --env-file .env live-trader
```

Use `--env-file .env`. Without it, the bot still reads its own `TRADER_*` settings from `.env`, but the
broker settings (`ALPACA_*`, `IRONBEAM_*`, `SIM_*`) are read only from the environment, so they would be
missing.

One setting can also be given on the command line:

```bash
uv run --env-file .env live-trader --execution-interval 10   # overrides TRADER_EXECUTION_INTERVAL_MINUTES
```

## Deployment

Run every bot from one checkout of `master` on the server. Each bot is a service in `docker-compose.yml`
that writes its own log folder:

| Bot | Broker variables | Logs |
|---|---|---|
| `alpaca` | `ALPACA_*` | `logs/alpaca/` |
| `ironbeam` | `IRONBEAM_*` | `logs/ironbeam/` |
| `simulated` | `SIM_*` (no broker, no real orders) | `logs/simulated/` |

All bots share `QUANTUMSIGNALS_API_KEY` and every `TRADER_*` setting. Each service sets its own
`TRADER_BROKER`, so that variable is ignored. A bot receives only the variables listed in
`docker-compose.yml`; an unset one falls back to the bot's default.

**Different instruments per bot.** Set `ALPACA_ALLOWED_SYMBOLS` and `IRONBEAM_ALLOWED_SYMBOLS` to give each bot
its own list; a bot whose variable is not set uses `TRADER_ALLOWED_SYMBOLS`. For example, futures on Ironbeam
and ETFs on Alpaca:

```bash
IRONBEAM_ALLOWED_SYMBOLS=M6E,M6B,M6A,MCL
ALPACA_ALLOWED_SYMBOLS=SPY,QQQ,GLD,SLV
```

With one shared list instead, instruments the Alpaca bot cannot trade (the currencies, see
[Symbols](#symbols)) are skipped but still take a share of its `TRADER_DAILY_START_CAPITAL`; give the
others their amounts with `TRADER_SYMBOL_CAPITAL` if that matters.

**First setup**

1. Clone the repository and stay on `master`.
2. Set the variables from `.env.example`, plus `COMPOSE_PROFILES=alpaca,ironbeam` for the bots to run.
3. Start them:

   ```bash
   docker compose up -d --build
   ```

**Day to day**

| Task | Command |
|---|---|
| Update after a merge or a settings change | `git pull`, then `docker compose up -d --build` |
| Follow one bot | `docker compose logs -f ironbeam` |
| Stop one bot (closes its positions) | `docker compose stop ironbeam` |
| Stop all bots | `docker compose stop` |
| See what runs | `docker compose ps` |

**Rules**

- **One bot per broker account.** Each bot closes everything on its account, so two bots must never share
  one.
- **Stop with `docker compose stop`**, which gives a bot 3 minutes to close its positions. `docker kill`
  closes nothing.
- A crash or reboot restarts the bots (`restart: unless-stopped`); on start, each closes what an earlier run
  left open.
- Use `TRADER_RUN_DAYS=0` (run every day). With `TRADER_RUN_DAYS=1` the bot exits after a day and the
  restart policy starts it again.
- A changed setting takes effect on the next `docker compose up -d`.
- A new setting in the code reaches the bots only once it is added to `docker-compose.yml`.

**Adding a broker** takes a service in `docker-compose.yml`, copied from `ironbeam` with the broker's name
and its own variables.

**Moving from the single `trader` service** (one-time, before pulling this version): stop the old bot with
`docker compose stop`, so it closes its positions and two bots never trade one account, then
`docker compose down`. Keep the settings in `.env` (add `COMPOSE_PROFILES=alpaca`), `git pull` and start as
above. Old logs stay in `logs/`; new ones go to `logs/alpaca/`.

## Brokers

Choose the broker with `TRADER_BROKER`, or under Docker Compose by starting that broker's service (for example `--profile ironbeam`). Start with the simulated broker, then a paper or demo account, and
move to a live account only once the results look right.

| `TRADER_BROKER` | Trades | Orders go to |
|---|---|---|
| `simulated` (default) | Anything, at made-up prices | Nowhere: no broker connection |
| `alpaca` | US stocks and ETFs | Your Alpaca paper or live account |
| `ironbeam` | CME Group futures | Your Ironbeam demo or live account |

At startup the log shows `DRY-RUN (simulated)` for the simulated broker and `LIVE (<BROKER>)` for any other
broker. `LIVE` only means that orders go to a broker account; whether that account uses real money depends on
the account (see below).

**The bot treats the whole account as its own.** When it closes positions (at the end of the day, at an exit
time, or when it stops), it cancels all working orders and closes all positions in the account, including
ones you opened by hand. Use a separate account for manual trading, and never run two bots on one account.

### Simulated

No credentials and no orders. Prices start from fixed values and move randomly by `SIM_PRICE_JITTER` (0.1% by
default), so profits and losses are not meaningful. Use it to check that signals arrive and that the bot
behaves as you expect.

### Alpaca

```env
TRADER_BROKER=alpaca
ALPACA_API_KEY=your_alpaca_api_key
ALPACA_SECRET_KEY=your_alpaca_secret_key
ALPACA_PAPER=true
```

- `ALPACA_PAPER=true` (the default) trades your paper account. `false` trades your live account with real
  money. Paper and live accounts have different API keys.
- Alpaca trades stocks and ETFs only, so futures signals are traded through a related ETF: for example the
  S&P 500 signal (`ES`) trades `SPY`. See [Symbols](#symbols).
- Where an ETF follows its future poorly, the bot adjusts and says so in the log: it warns at startup for
  natural gas (UNG's spread is larger than the signal's edge), skips crude oil on the few days a month USO
  holds a different contract month from the signal, and never trades the currency signals (their ETFs are
  closed when those signals trade).
- Buys can be fractional shares. Alpaca does not allow fractional short positions, so short positions are
  kept in whole shares and the remainder is carried over to the next order.
- Orders are market orders. With `ALPACA_USE_MARKET_ORDERS=false` they are limit orders at the last price.

### Ironbeam

```env
TRADER_BROKER=ironbeam
IRONBEAM_API_KEY=your_ironbeam_api_key
IRONBEAM_USERNAME=your_trader_id
IRONBEAM_PASSWORD=your_password
IRONBEAM_BASE_URL=https://api.ironbeamapi.com
TRADER_ALLOWED_SYMBOLS=MES,MNQ
```

**Demo and live accounts.** Ironbeam runs demo and live trading as separate environments, each with its own
API keys and host. The key decides which account you trade; there is no paper switch in the bot. Set
`IRONBEAM_BASE_URL` to the host Ironbeam gave you for your key (the default is
`https://api.ironbeamapi.com`). The startup line `Connected to Ironbeam … account=` shows which account is
used. If your login can see several accounts, set `IRONBEAM_ACCOUNT_ID`; otherwise leave it empty.

**Check the connection first.** This script logs in and prints the contract chosen for each symbol, quotes,
balances and positions. It places no orders:

```bash
uv run --env-file .env python scripts/smoke_ironbeam.py
```

**Contract size.** The bot trades whole contracts, long and short. The size is the one you name in
`TRADER_ALLOWED_SYMBOLS`:

| You write | Contract traded | Value of a 1-point move |
|---|---|---|
| `MES`, `MNQ`, `MYM`, `M2K` | Micro equity index futures | $5, $2, $0.50, $5 |
| `MCL`, `MGC`, `SIL` | Micro crude oil, gold, silver | $100, $10, $1,000 |
| `ES`, `NQ`, `YM`, `RTY` | Full-size equity index futures | $50, $20, $5, $50 |
| `CL`, `GC`, `SI`, `NG` | Full-size crude oil, gold, silver, natural gas | $1,000, $100, $5,000, $10,000 |
| `M6E`, `MJY`, `M6B`, `M6A` | Micro currency futures (euro, yen, pound, Australian dollar) | 12,500 EUR, 1,250,000 JPY, 6,250 GBP, 10,000 AUD per contract |
| `6E`, `6J`, `6B`, `6A` | Full-size currency futures | 125,000 EUR, 12,500,000 JPY, 62,500 GBP, 100,000 AUD per contract |

- Any other name for an instrument (`SPY`, `S&P500`, `Gold`) trades the full-size contract.
- Currency futures are priced in US dollars per unit of the currency, so a contract's value is the price
  times its size: one 6E at 1.08 is 1.08 × 125,000 = $135,000.
- Natural gas has no micro contract.
- Naming both sizes of one instrument (for example `ES,MES`) stops the bot at startup.

**Order size and margin.** Every order is at least one contract, whatever `TRADER_DAILY_START_CAPITAL` says.
One contract is worth the price times the point value above (one MES at 6,800 points is about $34,000; one ES
about $340,000). Repeated signals in the same direction add one contract per interval, and each contract uses
margin. On a small account, use micro contracts, few symbols and a long interval
(`TRADER_EXECUTION_INTERVAL_MINUTES=30` to `60`).

**Contract month.** Each day the bot picks, for each instrument, the listed contract month with the most open
interest among those more than `IRONBEAM_ROLL_DAYS` (5) days from expiry. While the account holds a contract,
the bot keeps trading that contract until the position is closed.

**Orders.** Orders are market orders. With `IRONBEAM_USE_MARKET_ORDERS=false` they are limit orders at the last
price; a limit order not filled within `IRONBEAM_FILL_TIMEOUT_S` (10 s) stays working until the next close
cancels it. Each request times out after `IRONBEAM_HTTP_TIMEOUT_S` (15 s), except placing an order, which
waits at least 35 s for Ironbeam's answer.

**Delayed prices.** Without a market-data subscription, quotes on a demo account can be about 10 minutes old.
The prices in the bot's log then differ from the fill prices, and the open profit and loss reported by
Ironbeam can be wrong. Realized profit and loss comes from the fills and is correct.

**Order checks.** Ironbeam can reject an order without giving a reason. To help find the cause, the bot logs
read-only checks around each order (about 1.5 s per order; they never block an order). Turn them off with
`IRONBEAM_DIAGNOSTICS=false`. Search the log for:

| Log text | Shows |
|---|---|
| `CHECK` (at startup) | Account trading state, margin available, held contracts, working orders, expiry, thin order books |
| `PRE-ORDER` | Position, order book, margin before and after, and the expected outcome |
| `ORDER RESULT` | Accepted or rejected, whether the expectation held, and the likely causes |
| `AFTER REJECTION` | Account state, all margin levels and the contract's trading session state |

The expected outcome is an estimate based on observed rejections, not a documented Ironbeam rule, and it can
be wrong. It never stops an order.

## Symbols

Set `TRADER_ALLOWED_SYMBOLS` to the instruments you want to trade, separated by commas. Each instrument has
several names, and any of them works: `ES`, `SPY` and `S&P500` all select the S&P 500 signal. It is required:
the bot does not start when it is empty, so an instrument added to this list later is never traded until you
name it.

| Instrument | Names you can use | Alpaca trades | Ironbeam trades |
|---|---|---|---|
| S&P 500 | `ES`, `S&P500`, `SPY`, `MES` | SPY | ES, or MES |
| Nasdaq 100 | `NQ`, `Nasdaq100`, `QQQ`, `MNQ` | QQQ | NQ, or MNQ |
| Dow Jones 30 | `YM`, `Dow30`, `Dow Jones`, `DIA`, `MYM` | DIA | YM, or MYM |
| Russell 2000 | `RTY`, `Russell2000`, `Russell 2000`, `IWM`, `M2K` | IWM | RTY, or M2K |
| Crude oil | `CL`, `Crude Oil`, `USO`, `MCL` | USO | CL, or MCL |
| Gold | `GC`, `Gold`, `GLD`, `MGC` | GLD | GC, or MGC |
| Silver | `SI`, `Silver`, `SLV`, `SIL` | SLV | SI, or SIL |
| Natural gas | `NG`, `Natural Gas`, `Gas`, `UNG` | UNG | NG |
| Euro | `6E`, `EUR_USD`, `EURUSD`, `Euro`, `FXE`, `M6E` | FXE | 6E, or M6E |
| Japanese yen | `6J`, `JPY_USD`, `YEN_USD`, `Yen`, `FXY`, `MJY` | FXY | 6J, or MJY |
| British pound | `6B`, `GBP_USD`, `GBPUSD`, `British Pound`, `FXB`, `M6B` | FXB | 6B, or M6B |
| Australian dollar | `6A`, `AUD_USD`, `AUDUSD`, `Australian Dollar`, `FXA`, `M6A` | FXA | 6A, or M6A |
| Apple | `AAPL` | AAPL | Not available |

On Ironbeam, the name you write decides the contract size: `MES` trades the micro contract, any other name for
the S&P 500 trades `ES` (see [Contract size](#ironbeam)). The ETFs Alpaca trades follow the futures closely but
not exactly. At startup the log lists how each name is
routed (`Symbol routing`).

**Currency signals trade early in the day.** The FX signals (6E, 6J, 6B, 6A) enter between about 02:30 and
04:05 New York time and exit at 14:55. The bot ignores signals before `TRADER_SESSION_START_TIME` (09:30 by
default), so to trade them set `TRADER_SESSION_START_TIME=02:00`. Each instrument still trades only inside its
own window, so the stock index signals are not affected. At startup, and at the start of each trading day,
the bot warns about any instrument whose entry window opens before the session starts, with the start time
to set.

Currencies trade on Ironbeam only. Alpaca's currency ETFs (FXE, FXY, FXB, FXA) trade only during stock
market hours, so orders sent at 03:00 would wait for the 09:30 open; the bot skips the currency signals on
Alpaca and says so at startup.

Your QuantumSignals subscription must include a signal for each instrument; at startup the bot warns about
instruments you have no subscription for.

## The momentum strategy

The default strategy (`TRADER_STRATEGY=momentum`). To trade at fixed times instead, see
[The schedule strategy](#the-schedule-strategy).

- **Timing.** The bot trades each instrument at most once per `TRADER_EXECUTION_INTERVAL_MINUTES` (5 by
  default), measured on the signals' own timestamps.
- **Direction.** An "up" signal buys one slice, a "down" signal sells one slice, and "stable" holds. Several
  signals in one direction build a larger position; signals in the other direction reduce it and can reverse
  it.
- **Smoothing.** Off by default: the direction comes from the signal at the decision point only. Set
  `TRADER_SMOOTHING_PERCENT` to decide on every signal since the previous decision instead (see
  [Smoothing](#smoothing)).
- **Slice size.** The capital for an instrument is spread over the day's intervals. With the default 5-minute
  interval there are 78 intervals in a 6.5-hour day, so each slice is worth about 1/78 of the instrument's
  capital.
- **Capital per instrument.** `TRADER_DAILY_START_CAPITAL` is split equally between the allowed instruments.
  To set amounts per instrument, use `TRADER_SYMBOL_CAPITAL`.
- **Broker as reference.** Before every order the bot reads the position from the broker, so a failed order, a
  partial fill or a manual trade is corrected at the next interval.

### Smoothing

`TRADER_SMOOTHING_PERCENT=X` makes the bot look at every signal it received for an instrument since its
previous decision, not only the last one. Up counts +1, stable 0 and down −1. The direction is the sign of
the sum, and the bot trades only if at least X% of those signals point that way; otherwise it holds, as for a
stable signal.

Example: with a 5-minute interval, the signals since the previous decision are down, down, down, down, up.

| Setting | Decision |
|---|---|
| `TRADER_SMOOTHING_PERCENT=0` (default, no smoothing) | Up: the last signal alone decides, so the bot buys a slice |
| `TRADER_SMOOTHING_PERCENT=80` | Down: the sum is −3 and 4 of 5 signals (80%) agree, so the bot sells a slice |
| `TRADER_SMOOTHING_PERCENT=90` | Hold: only 80% of the signals agree, less than 90% |

### Capital per instrument

```env
# Equal split: 100,000 / 2 = 50,000 each
TRADER_ALLOWED_SYMBOLS=ES,NQ
TRADER_DAILY_START_CAPITAL=100000

# Chosen amounts: 60,000 for ES and 40,000 for NQ
TRADER_ALLOWED_SYMBOLS=ES,NQ
TRADER_SYMBOL_CAPITAL=ES:60000,NQ:40000
```

Instruments not listed in `TRADER_SYMBOL_CAPITAL` share what is left of `TRADER_DAILY_START_CAPITAL` equally.
For example, with `TRADER_DAILY_START_CAPITAL=150000`, `TRADER_ALLOWED_SYMBOLS=RTY,YM,ES` and
`TRADER_SYMBOL_CAPITAL=RTY:100000`, RTY gets 100,000 and YM and ES get 25,000 each.

The bot warns at startup when an instrument in `TRADER_SYMBOL_CAPITAL` is not in `TRADER_ALLOWED_SYMBOLS` (its
amount is ignored), or when the listed amounts add up to more than `TRADER_DAILY_START_CAPITAL` (the
instruments not listed then get nothing).

## The schedule strategy

`TRADER_STRATEGY=schedule` trades each instrument only at the times listed in `TRADER_SCHEDULE`, and closes
the position at the exit time you give.

```env
TRADER_STRATEGY=schedule
TRADER_ALLOWED_SYMBOLS=MES,MCL
TRADER_SCHEDULE=MCL 10:45=2 10:50 10:55 11:00 exit=14:25; MES 09:45 09:50 exit=15:50
```

- One part per instrument, separated by `;`. Each instrument must also be in `TRADER_ALLOWED_SYMBOLS`. Under
  Docker Compose, `ALPACA_SCHEDULE` and `IRONBEAM_SCHEDULE` give each bot its own schedule (a quantity is
  shares on Alpaca and contracts on Ironbeam).
- Each `HH:MM` (in `TRADER_SESSION_TIMEZONE`) is a time to trade: the signal stamped at that minute decides.
  Up buys, down sells, stable does nothing. It trades 1 contract or share, or `N` with `=N`. Signals at other
  times are ignored.
- The position is held until `exit=HH:MM`, then closed over 5 minutes, centred: 2 contracts close at minutes
  2 and 4, 6 contracts as 1, 1, 2, 1, 1. Without `exit=`, it is closed at the session end.
- Example: MCL with quantities 2, 1, 1, 1 and signals up, stable, down, up is long 2, 2, 1, then 2.
- The bot does not start if `TRADER_SCHEDULE` is empty, cannot be read, or names an instrument that is not
  allowed. It warns about times outside the session hours, which are not traded.

The sizing settings of the momentum strategy are not used.

## The trading day

By default the bot runs until you stop it. Each weekday it trades from `TRADER_SESSION_START_TIME` (09:30) to
`TRADER_SESSION_END_TIME` (15:55), New York time. At the end of the day it closes all positions, logs a daily
summary and waits for the next trading day. When you stop the bot, it logs a summary of the whole run. Set
`TRADER_RUN_DAYS` to stop automatically after a number of days.

Weekends and US market holidays are skipped. On half days the session ends at 12:55 New York, while the
market is still open. Turn this off with `TRADER_US_MARKET_CALENDAR=false`. Unscheduled market closures are not
detected.

### Entry and exit times

Each signal publishes when it should be traded: an entry window and an exit time (for example, a gold signal
may enter between 09:30 and 09:50 and exit at 13:25 New York). The bot trades an instrument only inside its
entry window, then holds the position, and closes it at the exit time. It reads these times from QuantumSignals
at the start of each day and logs them with the prefix `[windows]`. If it cannot read them, it uses the last
known times; if it has none, it trades the whole session and keeps trying to read them every minute.

An entry window can be shorter than the interval; the bot then trades at most once in it. Closing at the exit
time requires `TRADER_CLOSE_ON_EXIT=true`. Turn this feature off with `TRADER_FOLLOW_SIGNAL_WINDOWS=false`.

### Ending every day flat

With `TRADER_CLOSE_ON_EXIT=true` (the default):

| Event | What the bot does |
|---|---|
| End of the trading day | Cancels working orders, closes all positions and checks with the broker. If something is still open, it tries again every minute for 10 minutes, then every 15 minutes until the next day |
| Ctrl-C, `docker compose stop`, `kill`, terminal closed, crash, signal stream lost | Closes all positions, then exits. A second Ctrl-C does not interrupt the closing; five more force the bot to quit |
| Forced stop (`kill -9`) or power cut | Nothing can run, so the next start closes what was left before trading |
| Computer asleep at the end of the day | Closes as soon as it wakes. Signals received late are not traded |

Trading does not start until the broker confirms the account is flat, so restarting during the day also closes
that day's positions. If the bot cannot close a position, it logs `STILL OPEN at the broker`: check for working
orders and close the position by hand.

If the outcome of an order is unknown (for example after a timeout), the bot sends it again only if the broker
confirms no order is still working. Otherwise the order could fill twice and reverse the position.

## Logs

The bot writes one log file per trading day to the `logs/` folder. Under Docker Compose each bot has its own folder: `logs/alpaca/`, `logs/ironbeam/` or `logs/simulated/`.

```
logs/session_<trading day>_<time the bot started>.log
```

For example, a bot started on Thursday at 09:00 and left running writes `session_2026-05-14_09-00-00.log`,
then `session_2026-05-15_09-00-00.log`, then `session_2026-05-18_09-00-00.log` for Monday. Restarting the bot
on the same day starts a second file for that day, such as `session_2026-05-18_14-30-15.log`. Messages logged
overnight go into the next trading day's file.

By default the bot prints the account (value, positions, profit and loss) after each trade. Set
`TRADER_ACCOUNT_INFO_INTERVAL_MINUTES` to print it every N minutes instead.

## Configuration reference

All settings are environment variables, set in `.env` or in the environment (for example from a secrets
manager). A value left empty or not set uses the default. Under Docker Compose, a bot receives only the
variables listed in `docker-compose.yml`.

### QuantumSignals and broker

| Variable | Default | Description |
|---|---|---|
| `QUANTUMSIGNALS_API_KEY` | (required) | Your QuantumSignals API key. Required with every broker |
| `TRADER_BROKER` | `simulated` | `simulated`, `alpaca`, `ironbeam`, or any other installed broker. Under Docker Compose, set by each service |
| `TRADER_STRATEGY` | `momentum` | Trading strategy: `momentum`, or `schedule` to trade at fixed times |
| `TRADER_ALLOWED_SYMBOLS` | (required) | Instruments to trade, comma-separated; see [Symbols](#symbols). The bot does not start when it is empty |

### Sizing and timing

| Variable | Default | Description |
|---|---|---|
| `TRADER_DAILY_START_CAPITAL` | `1000000` | Capital per day, split equally between instruments to size orders. It is not read from the account; set it to the amount you want the bot to use |
| `TRADER_SYMBOL_CAPITAL` | (empty) | Capital per instrument, for example `ES:60000,NQ:40000`. Any instrument name works |
| `TRADER_EXECUTION_INTERVAL_MINUTES` | `5` | Minutes between two trades of the same instrument |
| `TRADER_SMOOTHING_PERCENT` | `0` | `0` = no smoothing. `X` (1–100) = trade only if at least X% of the signals since the previous decision agree with their sum; see [Smoothing](#smoothing) |
| `TRADER_SCHEDULE` | (empty) | Schedule strategy only: the times each instrument trades and exits; see [The schedule strategy](#the-schedule-strategy) |

### Trading day

| Variable | Default | Description |
|---|---|---|
| `TRADER_SESSION_START_TIME` | `09:30` | Time trading starts each day (24-hour, `HH:MM`). `02:00` to trade the currency signals on Ironbeam |
| `TRADER_SESSION_END_TIME` | `15:55` | Time all positions are closed and the daily summary is logged |
| `TRADER_SESSION_TIMEZONE` | `America/New_York` | Time zone of the two times above |
| `TRADER_RUN_DAYS` | `0` | `0` runs until stopped; `N` stops after N trading days |
| `TRADER_US_MARKET_CALENDAR` | `true` | Skip US market holidays and end early on half days |
| `TRADER_FOLLOW_SIGNAL_WINDOWS` | `true` | Trade only inside each signal's entry window and close at its exit time |

### Closing positions

| Variable | Default | Description |
|---|---|---|
| `TRADER_CLOSE_ON_EXIT` | `true` | Close all positions at the end of each day, at exit times and when the bot stops |
| `TRADER_CLOSE_ON_START` | same as `TRADER_CLOSE_ON_EXIT` | Close positions left by an earlier run before trading |

### Other

| Variable | Default | Description |
|---|---|---|
| `TRADER_ACCOUNT_INFO_INTERVAL_MINUTES` | `0` | `0` prints the account after each trade; `N` prints it every N minutes |
| `TRADER_MAX_STREAM_RETRIES` | `5` | Reconnection attempts when the signal stream fails, before the bot stops |
| `TRADER_SIGNAL_QUEUE_MAXSIZE` | `0` | Maximum number of signals waiting to be processed; `0` means no limit |

### Simulated broker

| Variable | Default | Description |
|---|---|---|
| `SIM_PRICE_JITTER` | `0.001` | Random price movement as a fraction of the price; `0` keeps prices fixed |

### Alpaca

| Variable | Default | Description |
|---|---|---|
| `ALPACA_API_KEY` | (required) | Alpaca API key |
| `ALPACA_SECRET_KEY` | (required) | Alpaca secret key |
| `ALPACA_PAPER` | `true` | `true` trades the paper account; `false` the live account (real money) |
| `ALPACA_USE_MARKET_ORDERS` | `true` | `false` sends limit orders at the last price |
| `ALPACA_ALLOWED_SYMBOLS` | (empty) | Docker Compose only: instruments for the Alpaca bot, replacing `TRADER_ALLOWED_SYMBOLS` |
| `ALPACA_SCHEDULE` | (empty) | Docker Compose only: schedule for the Alpaca bot, replacing `TRADER_SCHEDULE` |

### Ironbeam

| Variable | Default | Description |
|---|---|---|
| `IRONBEAM_API_KEY` | (required) | Ironbeam API key |
| `IRONBEAM_USERNAME` | (empty) | Your trader ID |
| `IRONBEAM_PASSWORD` | (empty) | Your password (needed for some key types) |
| `IRONBEAM_ACCOUNT_ID` | (empty) | Account to trade; needed only if your login sees several accounts |
| `IRONBEAM_BASE_URL` | `https://api.ironbeamapi.com` | API host for your key's environment (demo or live) |
| `IRONBEAM_ROLL_DAYS` | `5` | Skip contract months this many days or fewer from expiry |
| `IRONBEAM_USE_MARKET_ORDERS` | `true` | `false` sends limit orders at the last price |
| `IRONBEAM_FILL_TIMEOUT_S` | `10` | Seconds to wait for a limit order to fill; an unfilled order stays working |
| `IRONBEAM_HTTP_TIMEOUT_S` | `15` | Timeout of each request, in seconds |
| `IRONBEAM_DIAGNOSTICS` | `true` | Log read-only account and margin checks around each order |
| `IRONBEAM_ALLOWED_SYMBOLS` | (empty) | Docker Compose only: instruments for the Ironbeam bot, replacing `TRADER_ALLOWED_SYMBOLS` |
| `IRONBEAM_SCHEDULE` | (empty) | Docker Compose only: schedule for the Ironbeam bot, replacing `TRADER_SCHEDULE` |

## Further documentation

- [docs/architecture.md](docs/architecture.md): how the code is organized, how orders are sized and placed,
  and how to run the tests.
- [docs/brokers.md](docs/brokers.md): the broker plugin system and how to add a broker.
- [docs/quantumsignals-client.md](docs/quantumsignals-client.md): using the QuantumSignals Python client
  directly.
- [scripts/README.md](scripts/README.md): manual test scripts.
