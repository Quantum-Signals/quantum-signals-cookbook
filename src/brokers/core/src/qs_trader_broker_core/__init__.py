"""Shared broker interface for the QuantumSignals live trader.

Every broker package depends on this package for the ``BrokerBase`` ABI and
returns ``OrderResult`` from ``place_order``. The always-available
``SimulatedBroker`` (``TRADER_BROKER=simulated``) ships here too, since it has no
external broker dependency.
"""

from __future__ import annotations

from .base import (
    BrokerBase,
    InstrumentKind,
    OrderResult,
    normalize_position_side,
)
from .settings import SimulatedSettings
from .simulated import SimContract, SimulatedBroker

__all__ = [
    "BrokerBase",
    "InstrumentKind",
    "OrderResult",
    "normalize_position_side",
    "SimContract",
    "SimulatedBroker",
    "SimulatedSettings",
]
