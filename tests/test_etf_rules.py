from datetime import date, timedelta

from qs_trader_broker_core import SimulatedBroker

from trader.etf_rules import ALLOWED, RULES, rule_for

FUT = {"secType": "FUT", "exchange": "NYMEX", "currency": "USD"}


def _mismatch_days(year: int, month: int) -> list[int]:
    rule = RULES[("CL", "USO")]
    d, days = date(year, month, 1), []
    while d.month == month:
        if d.weekday() < 5 and rule.mismatch_on(d):
            days.append(d.day)
        d += timedelta(days=1)
    return days


def test_uso_mismatch_days_october_2026_match_the_calendar():
    # USO rolls Oct 1-7 (5 trading days); the CL signal rolls Oct 14.
    assert _mismatch_days(2026, 10) == [8, 9, 12, 13, 14]


def test_uso_mismatch_days_skip_holidays():
    # USO rolls Nov 2-6; the CL signal rolls Nov 11 (Thanksgiving is not counted).
    assert _mismatch_days(2026, 11) == [9, 10, 11]


def test_rule_on_an_etf_broker():
    broker = SimulatedBroker()  # CL → USO, NG → UNG, ES → SPY
    assert rule_for(broker, "CL") == ("USO", RULES[("CL", "USO")])
    assert rule_for(broker, "NG")[1].action == "warn"
    assert rule_for(broker, "ES") == ("SPY", ALLOWED)


def test_futures_are_always_allowed():
    broker = SimulatedBroker(symbol_map={"CL": {"symbol": "CL", **FUT}, "NG": {"symbol": "NG", **FUT}})
    assert rule_for(broker, "CL") == (None, ALLOWED)
    assert rule_for(broker, "NG") == (None, ALLOWED)


def test_fx_is_never_traded_through_an_etf():
    broker = SimulatedBroker()  # 6E → FXE, 6J → FXY, 6B → FXB, 6A → FXA
    for signal, etf in (("6E", "FXE"), ("6J", "FXY"), ("6B", "FXB"), ("6A", "FXA")):
        found, rule = rule_for(broker, signal)
        assert (found, rule.action) == (etf, "skip")
        assert rule.skips_on(date(2026, 12, 14))


def test_fx_futures_are_allowed():
    broker = SimulatedBroker(symbol_map={"6E": {"symbol": "6E", **FUT}})
    assert rule_for(broker, "6E") == (None, ALLOWED)
