"""ETF-proxy rules: what to do when a broker trades a futures signal through an ETF.

Brokers that trade the future itself trade every signal normally. When a broker
trades a signal through an ETF, the rule for that (signal, ETF) pair in ``RULES``
applies; a pair not listed is allowed.

Skip days are worked out from two roll schedules, so no dates are stored. The
ETF moves to the next contract month over the first few trading days of each
month; the signal moves later. In between, the ETF and the signal follow
different months, and the signal is skipped (for CL/USO in October 2026: Oct 8-14).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Optional

from qs_trader_broker_core.base import BrokerBase
from trader.market_calendar import is_holiday

Action = Literal["allowed", "warn", "skip", "skip_on_mismatch"]


@dataclass(frozen=True)
class EtfRule:
    action: Action
    """allowed: trade normally. warn: trade, but warn at startup. skip: never trade, warn at startup.
    skip_on_mismatch: skip days when the ETF and the signal follow different months."""

    # Used by "warn" and "skip".
    reason: str = ""
    """Why the ETF is a poor stand-in for the future."""

    # Used by "skip_on_mismatch" only.
    etf_roll_days: int = 0
    """The ETF rolls over the first N trading days of each month."""
    signal_roll_days: int = 0
    """The signal rolls N business days before the month's last business day."""

    def skips_on(self, day: date) -> bool:
        """Whether the signal is not traded through the ETF on *day*."""
        return self.action == "skip" or self.mismatch_on(day)

    def mismatch_on(self, day: date) -> bool:
        if self.action != "skip_on_mismatch":
            return False
        etf_rolled = _nth_business_day(day.year, day.month, self.etf_roll_days)
        signal_rolls = _business_days_before(_last_business_day(day.year, day.month), self.signal_roll_days)
        return etf_rolled < day <= signal_rolls


# The currency signals trade from about 02:30 New York time; their ETFs only from 09:30.
_FX_SKIP = EtfRule(
    "skip",
    reason=(
        "the currency signals trade from about 02:30 New York time, when the ETF's market is closed; "
        "orders would wait for the 09:30 open and fill hours after the signal"
    ),
)

# Keyed by (signal, ETF). New pairs (for example metals: GC → GLD, SI → SLV) go here.
RULES: dict[tuple[str, str], EtfRule] = {
    ("NG", "UNG"): EtfRule(
        "warn",
        reason=(
            "UNG's bid-ask spread (about 9.5 bp in and out) is bigger than the NG "
            "signal's average edge (about 8 bp a day); consider not trading NG here"
        ),
    ),
    ("CL", "USO"): EtfRule("skip_on_mismatch", etf_roll_days=5, signal_roll_days=12),
    ("6E", "FXE"): _FX_SKIP,
    ("6J", "FXY"): _FX_SKIP,
    ("6B", "FXB"): _FX_SKIP,
    ("6A", "FXA"): _FX_SKIP,
}

ALLOWED = EtfRule("allowed")


def etf_traded(broker: BrokerBase, signal: str) -> Optional[str]:
    """The ETF this broker trades for *signal*, or ``None`` when it trades the future (or nothing)."""
    if broker.instrument_kind(signal) != "etf":
        return None
    contract = broker.resolve_contract(signal)
    if contract is None:
        return None
    # Alpaca returns the ticker as a string; the simulated broker returns a contract object.
    return contract if isinstance(contract, str) else contract.symbol


def rule_for(broker: BrokerBase, signal: str) -> tuple[Optional[str], EtfRule]:
    """The ETF traded for *signal* on this broker and the rule that applies to it."""
    etf = etf_traded(broker, signal)
    if etf is None:
        return None, ALLOWED
    return etf, RULES.get((signal, etf), ALLOWED)


def _business_day(d: date) -> bool:
    return d.weekday() < 5 and not is_holiday(d)


def _nth_business_day(year: int, month: int, n: int) -> date:
    d = date(year, month, 1) - timedelta(days=1)
    while n > 0:
        d += timedelta(days=1)
        if _business_day(d):
            n -= 1
    return d


def _last_business_day(year: int, month: int) -> date:
    d = date(year, month, calendar.monthrange(year, month)[1])
    while not _business_day(d):
        d -= timedelta(days=1)
    return d


def _business_days_before(d: date, n: int) -> date:
    while n > 0:
        d -= timedelta(days=1)
        if _business_day(d):
            n -= 1
    return d
