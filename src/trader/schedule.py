"""Reads ``TRADER_SCHEDULE`` for the ``schedule`` strategy.

One part per instrument, separated by ``;``::

    MCL 10:45=2 10:50 10:55 11:00 exit=14:25; MES 09:45 09:50

Each ``HH:MM`` is a time to trade, 1 contract or share unless ``=N`` says
otherwise. ``exit=HH:MM`` is when the position starts being closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

from qs_trader_symbols import canonicalize


@dataclass(frozen=True)
class Leg:
    symbol: str  # as written in the schedule
    slots: dict[time, float]  # time -> quantity
    exit: time | None = None


def parse_schedule(text: str) -> dict[str, Leg]:
    """Legs by canonical instrument name. Raises ``ValueError`` on a part it cannot read."""
    legs: dict[str, Leg] = {}
    for part in text.split(";"):
        words = part.split()
        if not words:
            continue
        symbol = words[0]
        key = canonicalize(symbol) or symbol
        if key in legs:
            raise ValueError(f"TRADER_SCHEDULE lists {symbol} twice")
        slots: dict[time, float] = {}
        exit_ = None
        for word in words[1:]:
            if word.lower().startswith("exit="):
                exit_ = _time(word[5:], symbol)
            else:
                when, _, qty = word.partition("=")
                slots[_time(when, symbol)] = _qty(qty or "1", symbol)
        if not slots:
            raise ValueError(f"TRADER_SCHEDULE: {symbol} has no trading times")
        if exit_ is not None and exit_ <= max(slots):
            raise ValueError(f"TRADER_SCHEDULE: {symbol} exits at {exit_:%H:%M}, before its last trade")
        legs[key] = Leg(symbol, slots, exit_)
    return legs


def exit_split(qty: float, minutes: int, whole: bool) -> list[float]:
    """How much to close each minute of the exit.

    Whole units: an equal split, with the leftover on evenly spaced minutes
    around the middle (over 5 minutes, 2 close at minutes 2 and 4; 6 as
    1, 1, 2, 1, 1). Otherwise an equal part each minute.
    """
    if not whole:
        return [qty / minutes] * minutes
    base, extra = divmod(round(qty), minutes)
    parts = [float(base)] * minutes
    for i in range(extra):
        parts[int((i + 0.5) * minutes / extra)] += 1
    return parts


def _time(text: str, symbol: str) -> time:
    try:
        hours, minutes = text.split(":")
        return time(int(hours), int(minutes))
    except ValueError:
        raise ValueError(f"TRADER_SCHEDULE: cannot read the time {text!r} for {symbol} (use HH:MM)") from None


def _qty(text: str, symbol: str) -> float:
    try:
        qty = float(text)
    except ValueError:
        qty = 0.0
    if qty <= 0:
        raise ValueError(f"TRADER_SCHEDULE: cannot read the quantity {text!r} for {symbol}")
    return qty
