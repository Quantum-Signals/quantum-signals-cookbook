from qs_trader_broker_alpaca import AlpacaBroker, AlpacaSettings


def test_instrument_kind_is_etf_for_every_tradable_signal():
    broker = AlpacaBroker(AlpacaSettings(api_key="k", secret_key="s"))  # not connected
    assert broker.instrument_kind("NG") == "etf"  # NG → UNG
    assert broker.instrument_kind("ES") == "etf"  # ES → SPY
    assert broker.instrument_kind("AAPL") == "etf"


def test_instrument_kind_is_none_for_a_non_equity_override():
    broker = AlpacaBroker(
        AlpacaSettings(api_key="k", secret_key="s"),
        symbol_map={"ES": {"symbol": "ES", "secType": "FUT"}},
    )
    assert broker.instrument_kind("ES") is None
