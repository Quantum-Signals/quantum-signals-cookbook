"""The schedule strategy: trade at fixed times (TRADER_SCHEDULE), exit spread over minutes."""

from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest
from loguru import logger
from qs_trader_broker_core import SimulatedBroker, SimulatedSettings

from trader.config import Settings
from trader.models import PerformanceTracker, Signal
from trader.schedule import exit_split, parse_schedule
from trader.strategy.schedule import ScheduleStrategy

NY = ZoneInfo("America/New_York")


@dataclass
class FakeSignal:
    symbol: str
    signal: int
    signal_time_utc: str
    model: str = "test-model"
    code_message: str = ""
    _null: bool = False

    def is_null_signal(self) -> bool:
        return self._null


def _at(hhmm: str) -> str:
    """UTC timestamp of *hhmm* New York time on 2026-12-18 (EST, UTC-5)."""
    hours, minutes = map(int, hhmm.split(":"))
    return f"2026-12-18T{hours + 5:02d}:{minutes:02d}:00Z"


def _ny(hhmm: str, seconds: int = 0) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(2026, 12, 18, hours, minutes, seconds, tzinfo=NY)


def _make(schedule: str, symbols: str = "ES,GC", **settings_kw):
    settings = Settings(
        _env_file=None,
        qs_api_key="test-key",
        strategy="schedule",
        allowed_symbols=symbols,
        schedule=schedule,
        **settings_kw,
    )
    broker = SimulatedBroker(SimulatedSettings(price_jitter=0.0))  # SPY 545, GLD 235
    broker.connect()
    perf = PerformanceTracker()
    return ScheduleStrategy(broker, perf, settings), broker, perf


def _held(broker, symbol: str = "SPY") -> float:
    for p in broker.get_positions_for_sync():
        if p["symbol"] == symbol:
            return float(p["qty"])
    return 0.0


# ----------------------------------------------------------------------
# Reading TRADER_SCHEDULE
# ----------------------------------------------------------------------
class TestParseSchedule:
    def test_slots_sizes_and_exit(self):
        legs = parse_schedule("MCL 10:45=2 10:50 exit=14:25; GLD 09:30")
        assert set(legs) == {"CL", "GC"}  # keyed by instrument, any alias
        cl = legs["CL"]
        assert cl.symbol == "MCL"
        assert cl.slots == {time(10, 45): 2.0, time(10, 50): 1.0}
        assert cl.exit == time(14, 25)
        assert legs["GC"].exit is None

    def test_empty_text_means_no_legs(self):
        assert parse_schedule("") == {}
        assert parse_schedule(" ; ") == {}

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("ES 9h45", "cannot read the time '9h45'"),
            ("ES 09:45=abc", "cannot read the quantity 'abc'"),
            ("ES 09:45=0", "cannot read the quantity '0'"),
            ("ES 09:45; SPY 10:00", "lists SPY twice"),
            ("ES exit=15:55", "has no trading times"),
            ("ES 10:00 exit=09:55", "before its last trade"),
        ],
    )
    def test_unreadable_schedules_say_what_is_wrong(self, text, message):
        with pytest.raises(ValueError, match=message):
            parse_schedule(text)

    def test_settings_refuse_an_unreadable_schedule(self):
        with pytest.raises(ValueError, match="cannot read the time"):
            Settings(_env_file=None, qs_api_key="k", schedule="ES 25:99")


class TestExitSplit:
    @pytest.mark.parametrize(
        ("contracts", "parts"),
        [
            (1, [0, 0, 1, 0, 0]),
            (2, [0, 1, 0, 1, 0]),
            (3, [1, 0, 1, 0, 1]),
            (4, [1, 1, 0, 1, 1]),
            (5, [1, 1, 1, 1, 1]),
            (6, [1, 1, 2, 1, 1]),
            (7, [1, 2, 1, 2, 1]),
            (8, [2, 1, 2, 1, 2]),
            (9, [2, 2, 1, 2, 2]),
            (10, [2, 2, 2, 2, 2]),
            (11, [2, 2, 3, 2, 2]),
        ],
    )
    def test_whole_contracts_follow_the_qsec_table(self, contracts, parts):
        assert exit_split(contracts, 5, whole=True) == parts

    def test_fractional_positions_close_an_equal_part_each_minute(self):
        assert exit_split(10.0, 5, whole=False) == [2.0] * 5


# ----------------------------------------------------------------------
# Entries
# ----------------------------------------------------------------------
class TestEntries:
    def test_up_at_a_slot_buys_its_size(self):
        strategy, broker, perf = _make("ES 10:45=2 10:50")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        assert _held(broker) == 2
        assert perf.order_counts()["BUY"] == 1

    def test_down_sells_and_can_go_short(self):
        strategy, broker, _ = _make("ES 10:45=2 10:50")
        strategy.handle_signal(FakeSignal("ES", Signal.DOWN, _at("10:45")))
        assert _held(broker) == -2

    def test_stable_trades_nothing(self):
        strategy, broker, perf = _make("ES 10:45")
        strategy.handle_signal(FakeSignal("ES", Signal.STABLE, _at("10:45")))
        assert _held(broker) == 0
        assert perf.symbol_stats["ES"].signal_counts[Signal.STABLE] == 1  # still a decision

    def test_signals_between_slots_are_ignored(self):
        strategy, broker, perf = _make("ES 10:45")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:44")))
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:46")))
        assert _held(broker) == 0
        assert perf.decisions_executed == 0

    def test_each_slot_trades_once(self):
        strategy, broker, _ = _make("ES 10:45")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))  # repeated
        assert _held(broker) == 1

    def test_the_qsec_example(self):
        # CL slots 2, 1, 1, 1 with decisions long, flat, short, long: long 2, 2, 1, 2.
        strategy, broker, _ = _make("ES 10:45=2 10:50 10:55 11:00")
        held = []
        for hhmm, sig in [("10:45", Signal.UP), ("10:50", Signal.STABLE), ("10:55", Signal.DOWN), ("11:00", Signal.UP)]:
            strategy.handle_signal(FakeSignal("ES", sig, _at(hhmm)))
            held.append(_held(broker))
        assert held == [2, 2, 1, 2]

    def test_other_instruments_are_ignored(self):
        strategy, broker, _ = _make("ES 10:45", symbols="ES,NQ")
        strategy.handle_signal(FakeSignal("NQ", Signal.UP, _at("10:45")))
        assert broker.get_positions_for_sync() == []

    def test_a_new_day_trades_the_slots_again(self):
        strategy, broker, _ = _make("ES 10:45")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        strategy.reset_for_new_day()
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        assert _held(broker) == 2


class TestSettingsChecks:
    def test_an_empty_schedule_is_refused(self):
        with pytest.raises(ValueError, match="TRADER_SCHEDULE is empty"):
            _make("")

    def test_instruments_must_be_allowed(self):
        with pytest.raises(ValueError, match="NQ, which TRADER_ALLOWED_SYMBOLS does not list"):
            _make("ES 10:45; NQ 10:45", symbols="ES")

    def test_warns_about_times_outside_the_session(self):
        lines: list[str] = []
        sink = logger.add(lambda m: lines.append(m.record["message"]), level="WARNING")
        try:
            _make("ES 03:00 10:00 exit=15:55", session_start_time="09:30", session_end_time="15:55")
        finally:
            logger.remove(sink)
        assert lines == ["[schedule] ES: 03:00, 15:55 outside the session (09:30–15:55)"]


# ----------------------------------------------------------------------
# Exits
# ----------------------------------------------------------------------
class TestExits:
    def test_whole_position_closes_over_five_minutes(self):
        strategy, broker, perf = _make("ES 10:45=2 10:50 exit=14:25")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:50")))
        assert _held(broker) == 3

        held = []
        for minute in range(5):
            strategy.tick(_ny(f"14:{25 + minute}", seconds=5))
            held.append(_held(broker))
        assert held == [2, 2, 1, 1, 0]  # 3 contracts: minutes 1, 3 and 5
        assert perf.order_counts()["SELL"] == 3

    def test_each_exit_minute_trades_once_even_if_the_position_lags(self, monkeypatch):
        strategy, broker, perf = _make("ES 10:45=6 exit=14:25")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        stale = broker.get_positions_for_sync()
        with monkeypatch.context() as m:
            m.setattr(broker, "get_positions_for_sync", lambda: stale)
            for second in range(5):
                strategy.tick(_ny("14:25", seconds=second))
        assert _held(broker) == 5
        assert perf.order_counts()["SELL"] == 1

    def test_nothing_happens_before_the_exit_time(self):
        strategy, broker, _ = _make("ES 10:45 exit=14:25")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        strategy.tick(_ny("14:24", seconds=59))
        assert _held(broker) == 1

    def test_short_positions_are_bought_back(self):
        strategy, broker, perf = _make("ES 10:45=2 exit=14:25")
        strategy.handle_signal(FakeSignal("ES", Signal.DOWN, _at("10:45")))
        for minute in range(5):
            strategy.tick(_ny(f"14:{25 + minute}"))
        assert _held(broker) == 0
        assert perf.order_counts()["COVER"] == 2

    def test_a_late_start_catches_up_and_ends_flat(self):
        strategy, broker, _ = _make("ES 10:45=4 exit=14:25")
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        strategy.tick(_ny("14:31"))  # first look after the window
        assert _held(broker) == 0

    def test_fractional_positions_close_in_equal_parts(self):
        strategy, broker, _ = _make("GC 09:30=2.5 exit=13:25")
        strategy.handle_signal(FakeSignal("GC", Signal.UP, _at("09:30")))
        held = []
        for minute in range(5):
            strategy.tick(_ny(f"13:{25 + minute}"))
            held.append(_held(broker, "GLD"))
        assert held == pytest.approx([2, 1.5, 1, 0.5, 0])

    def test_a_slot_signal_arriving_after_the_exit_is_not_traded(self):
        # e.g. the 10:45 signal delivered late, once the 14:25 exit has started
        strategy, broker, _ = _make("ES 10:45 exit=14:25")
        strategy.tick(_ny("14:25"))
        strategy.handle_signal(FakeSignal("ES", Signal.UP, _at("10:45")))
        assert _held(broker) == 0

    def test_the_app_leaves_exits_to_the_strategy(self):
        assert ScheduleStrategy.manages_exits is True
