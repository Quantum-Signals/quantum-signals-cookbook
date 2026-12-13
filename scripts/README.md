# Scripts

Manual tools for checking a setup. They are not part of the automated test
suite (`tests/`).

| Script | What it does | Needs |
|---|---|---|
| `smoke_qs_connection.py` | Validates your API key, prints the signal catalog and streams live signals. Places no orders | `QUANTUMSIGNALS_API_KEY` in the environment or `.env` |
| `smoke_ironbeam.py` | Logs in to Ironbeam, picks the account, chooses the contract month for each allowed symbol, and prints quotes, balances and positions. Places no orders | `IRONBEAM_*` and `TRADER_ALLOWED_SYMBOLS` in the environment or `.env` |
| `smoke_multiday_supervisor.py` | Runs the bot's multi-day loop offline, with a fast clock and fake signals, to check day changes and log files | Nothing: no API key or network |

## Running

```bash
uv run python scripts/smoke_qs_connection.py
uv run python scripts/smoke_ironbeam.py
uv run python scripts/smoke_multiday_supervisor.py --days 3
```

`smoke_multiday_supervisor.py` writes log files to `logs/` like a real run. Use
`--help` to see its options. Its `--clean` option deletes the whole `logs/`
folder first, including the logs of real runs.
