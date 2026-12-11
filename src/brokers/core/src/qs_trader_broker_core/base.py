from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal, Optional

#: How a broker trades a signal: the futures contract itself, or an exchange-traded
#: share (an ETF such as UNG for NG, or a stock). Only this difference changes the
#: ETF-proxy rules; full size, E-mini and micro futures are all ``"future"``.
InstrumentKind = Literal["future", "etf"]


@dataclass
class OrderResult:
    """Broker-agnostic result of a ``place_order`` call.

    Every broker returns this shape so callers never inspect broker-native
    objects. ``price`` is the actual fill price when known (the broker extracts
    it from the underlying order/trade), or ``None`` if the order did not fill in
    time. ``raw`` holds the native result (e.g. an Alpaca order dict) as an
    escape hatch for broker-specific follow-up.
    """

    id: str
    symbol: str
    action: str
    qty: float
    price: Optional[float]
    status: str
    raw: object = None


def normalize_position_side(side: object, *, qty: float = 0.0) -> str:
    """Return ``"long"`` or ``"short"`` from broker position side fields.

    Alpaca-py exposes ``PositionSide`` enums whose ``str()`` is
    ``"PositionSide.SHORT"``, not ``"short"`` — normalize via ``.value``.
    """
    if side is not None and hasattr(side, "value"):
        label = str(side.value).lower()
        if label in ("long", "short"):
            return label
    label = str(side or ("long" if qty >= 0 else "short")).lower()
    return "short" if "short" in label else "long"


class BrokerBase(ABC):
    """Common interface for live and simulated brokers.

    Each subclass wraps one broker's API (e.g. Alpaca) or the simulator, and
    exposes it to the strategy layer through this interface. The strategy never
    inspects broker-native objects: it calls ``resolve_contract`` to turn a
    QuantumSignals symbol into an opaque *contract*, then threads that contract
    back through ``get_last_price`` and ``place_order``. Implementers are free
    to make ``contract`` whatever their broker needs (a ticker string, a
    broker-native contract object, a dataclass); callers only pass it around.

    A broker owns its own configuration: its ``__init__`` self-loads settings
    from the environment (e.g. a ``pydantic_settings.BaseSettings`` reading
    ``ALPACA_*``), so ``create_broker`` constructs it with no arguments and the
    app passes it nothing. Accept an optional pre-built settings object for test
    injection.

    To add a broker, subclass this and implement all abstract methods. Follow
    the per-method contracts below — especially the ``None`` conventions, which
    the strategy layer relies on to skip untradable symbols and failed orders.

    Declare broker capabilities the strategy layer branches on (e.g.
    ``supports_fractional``) via class attributes so the app never has to know
    a broker by name.
    """

    #: Whether this broker can fill fractional-share quantities. The strategy
    #: layer reads this (never a broker name) to decide whole-share vs.
    #: fractional order sizing. Override to ``True`` on brokers that support it.
    supports_fractional: bool = False

    #: Set to ``True`` by ``place_order`` when it returns ``None`` because the
    #: order was definitely refused or never sent, so nothing can fill. Leave it
    #: ``False`` when the outcome is unknown (timeout, dropped connection, server
    #: error). The app clears it before a closing order and resends only when it
    #: is ``True``: resending an order that then fills would flip the position.
    last_order_not_placed: bool = False

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def resolve_contract(self, qs_symbol: str) -> Optional[object]:
        """Resolve a QuantumSignals symbol to an opaque broker contract.

        Returns an object the strategy passes back to ``get_last_price`` and
        ``place_order`` untouched, or ``None`` when the symbol is **not tradable
        on this broker** — the strategy treats ``None`` as "skip this symbol".

        Behaviour for symbols **not** in the broker's symbol map is
        broker-specific and intentionally so; document your choice:
          - ``AlpacaBroker`` treats an unmapped symbol as a direct ticker, and
            returns ``None`` for mapped non-equity (``secType != "STK"``) specs,
            since Alpaca trades equities/ETFs only.
          - ``SimulatedBroker`` auto-creates a placeholder contract so the
            simulated broker can exercise any symbol.
          - A broker with a fixed instrument set may return ``None`` for any
            symbol not in its map.

        Implementations may cache resolved contracts.
        """
        ...

    @abstractmethod
    def instrument_kind(self, qs_symbol: str) -> Optional[InstrumentKind]:
        """Say whether this broker trades *qs_symbol* as a ``"future"`` or an ``"etf"``.

        Returns ``None`` when the symbol is not tradable here. The core reads this,
        never a broker name, to apply the ETF-proxy rules (e.g. warn when NG can only
        be traded through UNG). Answer from the broker's own symbol map: no network
        call, since the app may ask before connecting and for every signal.
        """
        ...

    @abstractmethod
    def get_last_price(self, contract: object) -> Optional[float]:
        """Latest/last-trade price for *contract*, or ``None`` if unavailable.

        *contract* is whatever ``resolve_contract`` returned. Return ``None``
        (rather than raising) on transient data errors so callers can fall back;
        connection-level failures may raise for the caller's retry logic.
        """
        ...

    @abstractmethod
    def place_order(
        self,
        contract: object,
        action: str,
            qty: float,
        price: Optional[float] = None,
        position_intent: Optional[str] = None,
    ) -> Optional[OrderResult]:
        """Submit an order and return an :class:`OrderResult`, or ``None``.

        Args:
            contract: the opaque object from ``resolve_contract``.
            action: ``"BUY"`` or ``"SELL"`` (case-insensitive).
            qty: order quantity; may be fractional where the broker allows it.
            price: limit price. When ``None`` (or ``settings.use_market_orders``)
                the order is placed at market.
            position_intent: ``"open"`` or ``"close"``, or ``None`` if the
                broker does not need it. Brokers map this to broker-native
                intents (e.g. Alpaca's BUY_TO_OPEN / SELL_TO_CLOSE).

        Returns ``None`` when the order is rejected or otherwise not submitted —
        the strategy treats ``None`` as a failed leg and re-plans on the next
        interval. Set ``last_order_not_placed`` when the refusal is certain, or
        a failed closing order will not be retried. On success, ``OrderResult.price`` is the fill price when known
        (the broker extracts it from its native result) or ``None`` if the
        order had not filled before the poll timeout.
        """
        ...

    @abstractmethod
    def get_account_summary(self) -> dict: ...

    @abstractmethod
    def get_open_positions(self) -> list[dict]: ...

    @abstractmethod
    def get_positions_for_sync(self) -> list[dict]:
        """Return positions with symbol, signed qty, and average entry price."""
        ...

    def cancel_working_orders(self) -> bool:
        """Cancel every order still working on the account.

        Return ``True`` only when the broker confirms that none is left, so
        nothing can fill afterwards. The app calls this before closing positions:
        a working order that fills later would reopen one. Without it (the
        default, ``False``) an order that may still fill is never sent again.
        """
        return False

    def startup_entitlement_warnings(self, canonical_symbols: list[str]) -> list[str]:
        """Return warnings for symbols this broker cannot trade (startup check only).

        Called once at process start — not on every order. Subclasses override
        to add broker-specific account/asset checks.
        """
        warnings: list[str] = []
        for canon in canonical_symbols:
            if self.resolve_contract(canon) is None:
                warnings.append(f"{canon} has no tradable contract on this broker")
        return warnings
