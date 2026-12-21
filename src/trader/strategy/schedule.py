"""Trade at fixed times of day (``TRADER_STRATEGY=schedule``, times in ``TRADER_SCHEDULE``).

At each time listed for an instrument, the signal stamped that minute decides:
UP buys the listed quantity, DOWN sells it, STABLE does nothing. The position
is held until the instrument's exit time, then closed over ``EXIT_MINUTES``.
Orders are planned from the broker's position, as in the momentum strategy.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, time
from zoneinfo import ZoneInfo

from loguru import logger
from qs_trader_broker_core.base import BrokerBase
from qs_trader_symbols import canonicalize, is_symbol_allowed, parse_allowed_symbols

from trader.config import Settings
from trader.etf_rules import rule_for
from trader.market_calendar import NEW_YORK
from trader.models import PerformanceTracker, Signal, fmt_price, sig_label
from trader.schedule import exit_split, parse_schedule
from trader.signal_windows import SignalWindows
from trader.strategy.base import StrategyBase
from trader.strategy.momentum import (
    _DUST_QTY,
    _broker_state,
    _fmt_qty,
    _fmt_signed_qty,
    _instrument_label,
    _map_trade_action,
    _plan_legs,
    _position_symbol,
    _signal_ts_epoch,
    _snap_target,
    _wait_opposite_cleared,
)

EXIT_MINUTES = 5  # each exit is spread over this many minutes, as in QSEC


class ScheduleStrategy(StrategyBase):
    """Trades each instrument at the times listed in ``TRADER_SCHEDULE``."""

    manages_exits = True

    def __init__(
        self,
        broker: BrokerBase,
        perf: PerformanceTracker,
        settings: Settings,
        windows: SignalWindows | None = None,  # not used: the schedule sets the times
    ) -> None:
        self.broker = broker
        self.perf = perf
        self._settings = settings
        self._tz = ZoneInfo(settings.session_timezone)
        self._legs = parse_schedule(settings.schedule)
        if not self._legs:
            raise ValueError("TRADER_SCHEDULE is empty: list the times to trade (see README, The schedule strategy)")
        allowed = parse_allowed_symbols(settings.allowed_symbols)
        missing = [leg.symbol for leg in self._legs.values() if not is_symbol_allowed(leg.symbol, allowed)]
        if missing:
            raise ValueError(f"TRADER_SCHEDULE trades {', '.join(missing)}, which TRADER_ALLOWED_SYMBOLS does not list")

        self._traded: set[tuple[str, time]] = set()  # slots already decided today
        self._exit_qty: dict[str, float] = {}  # position when its exit started
        self._exit_minute: dict[str, int] = {}  # last exit minute handled

        start, end = _hhmm(settings.session_start_time), _hhmm(settings.session_end_time)
        for leg in self._legs.values():
            slots = "  ".join(f"{t:%H:%M}={q:g}" for t, q in sorted(leg.slots.items()))
            exit_ = f"{leg.exit:%H:%M}" if leg.exit else "at session end"
            logger.info(f"Schedule {leg.symbol}: {slots}  exit {exit_}")
            outside = [t for t in [*leg.slots, leg.exit] if t is not None and not start <= t < end]
            if outside:
                logger.warning(
                    f"[schedule] {leg.symbol}: {', '.join(f'{t:%H:%M}' for t in sorted(outside))} "
                    f"outside the session ({start:%H:%M}–{end:%H:%M})"
                )

    def reset_for_new_day(self) -> None:
        self._traded.clear()
        self._exit_qty.clear()
        self._exit_minute.clear()

    def handle_signal(self, signal: object) -> None:
        if signal.is_null_signal():
            return
        canon = canonicalize(signal.symbol) or signal.symbol
        leg = self._legs.get(canon)
        if leg is None:
            return
        stamped = datetime.fromtimestamp(_signal_ts_epoch(signal.signal_time_utc), UTC).astimezone(self._tz)
        slot = time(stamped.hour, stamped.minute)
        if slot not in leg.slots or (canon, slot) in self._traded or canon in self._exit_qty:
            return
        self._traded.add((canon, slot))

        sig = signal.signal
        self.perf.record_signal(canon, sig)
        logger.info(f"Signal  {signal.symbol}  {sig_label(sig)}  slot {slot:%H:%M}")
        if sig == Signal.STABLE:
            return
        etf, rule = rule_for(self.broker, canon)
        if rule.skips_on(stamped.astimezone(NEW_YORK).date()):
            logger.info(f"  -> {canon}: not traded through {etf} today — {rule.reason}")
            return
        qty = leg.slots[slot] if sig == Signal.UP else -leg.slots[slot]
        self._move(canon, delta=qty)

    def tick(self, now: datetime | None = None) -> None:
        """Close each instrument over the minutes after its exit time."""
        now = (now or datetime.now(self._tz)).astimezone(self._tz)
        for canon, leg in self._legs.items():
            if leg.exit is None:
                continue
            start = datetime.combine(now.date(), leg.exit, tzinfo=self._tz)
            if now < start:
                continue
            minute = min(int((now - start).total_seconds() // 60), EXIT_MINUTES - 1)
            # Once per minute: the broker's position can lag behind a fill, and
            # selling again on a stale one would close too much.
            if self._exit_minute.get(canon) == minute:
                continue
            if canon not in self._exit_qty:
                pos_sym = _position_symbol(self.broker.resolve_contract(canon), canon)
                self._exit_qty[canon] = _broker_state(self.broker, pos_sym)[0]
            self._exit_minute[canon] = minute
            held = self._exit_qty[canon]
            whole = not self.broker.supports_fractional or held == int(held)
            left = sum(exit_split(abs(held), EXIT_MINUTES, whole)[minute + 1:])  # still open after this minute
            if abs(held) > _DUST_QTY:
                self._move(canon, keep=left)

    def _move(self, canon: str, delta: float = 0.0, keep: float | None = None) -> None:
        """Buy (+) or sell (-) *delta* of *canon*, or with *keep*, close all but that much."""
        contract = self.broker.resolve_contract(canon)
        if contract is None:
            logger.warning(f"  -> No tradable contract for {canon}")
            return
        pos_sym = _position_symbol(contract, canon)
        label = _instrument_label(contract, canon)
        price = self.broker.get_last_price(contract)
        if price is None:
            logger.warning(f"  -> No market data for {label}")
            return
        multiplier = self._settings.contract_multipliers.get(pos_sym, 1.0)
        fractional = self.broker.supports_fractional
        current, avail_close, avg_entry = _broker_state(self.broker, pos_sym)
        ideal = current + delta if keep is None else math.copysign(min(abs(current), keep), current)
        target, _ = _snap_target(ideal, fractional)

        prev_intent = None
        for leg in _plan_legs(current, target, avail_close, fractional):
            if leg.intent == "open" and prev_intent == "close" and not _wait_opposite_cleared(
                self.broker, pos_sym, leg.action
            ):
                logger.warning(f"  -> Broker still shows the opposite {pos_sym} position — open leg skipped")
                return
            if self.broker.place_order(contract, leg.action, leg.qty, price, position_intent=leg.intent) is None:
                logger.warning(f"  -> {leg.action} {_fmt_qty(leg.qty)}x {label} failed")
                return
            self.perf.record_trade(canon, _map_trade_action(leg.action, leg.intent), leg.qty)
            signed = leg.qty if leg.action == "BUY" else -leg.qty
            logger.info(
                f"  -> {leg.action} {_fmt_qty(leg.qty)}x {label} @ {fmt_price(price)}  "
                f"(net: {_fmt_signed_qty(current)} → {_fmt_signed_qty(current + signed)})"
            )
            if leg.intent == "close" and avg_entry is not None:
                pnl = (price - avg_entry) * -signed * multiplier
                self.perf.record_close(canon, pnl, Signal.UP if signed < 0 else Signal.DOWN)
            current += signed
            prev_intent = leg.intent


def _hhmm(text: str) -> time:
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))
