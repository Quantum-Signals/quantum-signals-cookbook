from qs_trader_broker_core import SimContract, SimulatedBroker


class TestSimulatedBroker:
    def test_connect_disconnect(self):
        broker = SimulatedBroker()
        broker.connect()
        broker.disconnect()

    def test_resolve_known_symbol(self):
        broker = SimulatedBroker()
        contract = broker.resolve_contract("ES")
        assert isinstance(contract, SimContract)
        assert contract.symbol == "SPY"
        assert contract.sec_type == "STK"
        assert contract.exchange == "SMART"

    def test_resolve_unknown_symbol_auto_creates(self):
        broker = SimulatedBroker()
        contract = broker.resolve_contract("UNKNOWN")
        assert isinstance(contract, SimContract)
        assert contract.symbol == "UNKNOWN"
        assert contract.exchange == "SIM"

    def test_get_last_price_returns_float(self):
        broker = SimulatedBroker()
        contract = broker.resolve_contract("ES")
        price = broker.get_last_price(contract)
        assert isinstance(price, float)
        assert price > 0

    def test_get_last_price_unknown_symbol_defaults(self):
        broker = SimulatedBroker()
        contract = SimContract(symbol="XYZ", sec_type="FUT", exchange="SIM", currency="USD")
        price = broker.get_last_price(contract)
        assert isinstance(price, float)
        assert price > 0

    def test_place_buy_order(self):
        broker = SimulatedBroker()
        contract = broker.resolve_contract("ES")
        order = broker.place_order(contract, "BUY", 1, 5450.0)

        assert order is not None
        assert order.action == "BUY"
        assert order.qty == 1
        assert order.status == "FILLED"

        positions = broker.get_open_positions()
        assert len(positions) == 1
        assert positions[0]["symbol"] == "SPY"
        assert positions[0]["pos"] == 1

    def test_place_sell_closes_position(self):
        broker = SimulatedBroker()
        contract = broker.resolve_contract("ES")
        broker.place_order(contract, "BUY", 1, 5450.0)
        broker.place_order(contract, "SELL", 1, 5460.0)

        positions = broker.get_open_positions()
        assert len(positions) == 0

    def test_account_summary(self):
        broker = SimulatedBroker()
        summary = broker.get_account_summary()
        assert "net_liquidation" in summary
        assert "buying_power" in summary
        assert summary["net_liquidation"] == 100_000.0


def test_instrument_kind_follows_the_simulated_map():
    broker = SimulatedBroker()
    assert broker.instrument_kind("ES") == "etf"  # ES → SPY
    assert broker.instrument_kind("NG") == "etf"  # NG → UNG, like Alpaca
    assert broker.instrument_kind("UNKNOWN") == "future"  # auto-created as FUT
    futures = SimulatedBroker(
        symbol_map={"ES": {"symbol": "ES", "secType": "FUT", "exchange": "CME", "currency": "USD"}}
    )
    assert futures.instrument_kind("ES") == "future"
