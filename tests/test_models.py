from trader.models import PerformanceTracker, Signal, fmt_price


class TestPerformanceTracker:
    def test_initial_state(self):
        pt = PerformanceTracker()
        assert pt.total_trades == 0
        assert pt.winning_trades == 0
        assert pt.losing_trades == 0
        assert pt.gross_pnl == 0.0
        assert pt.win_rate == 0.0

    def test_record_winning_trade(self):
        pt = PerformanceTracker()
        pt.record_close("ES", 250.0, Signal.UP)

        assert pt.total_trades == 1
        assert pt.winning_trades == 1
        assert pt.losing_trades == 0
        assert pt.gross_pnl == 250.0
        assert pt.win_rate == 1.0

    def test_record_losing_trade(self):
        pt = PerformanceTracker()
        pt.record_close("NQ", -100.0, Signal.DOWN)

        assert pt.total_trades == 1
        assert pt.winning_trades == 0
        assert pt.losing_trades == 1
        assert pt.gross_pnl == -100.0
        assert pt.win_rate == 0.0

    def test_mixed_trades_win_rate(self):
        pt = PerformanceTracker()
        pt.record_close("ES", 300.0, Signal.UP)
        pt.record_close("NQ", -50.0, Signal.DOWN)
        pt.record_close("YM", 100.0, Signal.UP)

        assert pt.total_trades == 3
        assert pt.winning_trades == 2
        assert pt.losing_trades == 1
        assert pt.gross_pnl == 350.0
        assert pt.win_rate == pytest.approx(2 / 3)

    def test_trade_log_populated(self):
        pt = PerformanceTracker()
        pt.record_close("ES", 100.0, Signal.UP)

        assert len(pt._trade_log) == 1
        entry = pt._trade_log[0]
        assert entry["symbol"] == "ES"
        assert entry["pnl"] == 100.0
        assert entry["direction"] == Signal.UP
        assert "closed_at" in entry

    def test_summary_format(self):
        pt = PerformanceTracker()
        pt.record_close("ES", 500.0, Signal.UP)
        s = pt.summary()
        assert "Closed=1" in s
        assert "Win%=100.0%" in s
        assert "W=1" in s
        assert "L=0" in s

    def test_order_counts_sum_across_symbols(self):
        pt = PerformanceTracker()
        pt.record_trade("ES", "BUY", 2)
        pt.record_trade("NQ", "SHORT", 1)
        pt.record_trade("ES", "SELL", 0.5)
        assert pt.order_counts() == {"BUY": 1, "SELL": 1, "SHORT": 1, "COVER": 0}

    def test_each_fill_counts_once_whatever_its_size(self):
        # A close that fills 19 whole shares and then 3.9597 is two fills, not 20.
        pt = PerformanceTracker()
        pt.record_trade("ES", "SELL", 19)
        pt.record_trade("ES", "SELL", 3.9597)
        stats = pt.symbol_stats["ES"]
        assert stats.trade_counts["SELL"] == 2
        assert stats.traded_qty["SELL"] == pytest.approx(22.9597)

    def test_reset_clears_fills_and_quantities(self):
        pt = PerformanceTracker()
        pt.record_trade("ES", "BUY", 4.5)
        pt.reset()
        stats = pt.symbol_stats["ES"]
        assert stats.trade_counts["BUY"] == 0
        assert stats.traded_qty["BUY"] == 0.0

    def test_zero_pnl_counts_as_loss(self):
        pt = PerformanceTracker()
        pt.record_close("ES", 0.0, Signal.UP)
        assert pt.losing_trades == 1
        assert pt.winning_trades == 0


import pytest


def test_fmt_price_keeps_the_decimals_of_currency_prices():
    assert fmt_price(6800.25) == "6,800.25"
    assert fmt_price(72.0) == "72.00"
    assert fmt_price(1.08275) == "1.08275"
    assert fmt_price(0.0062455) == "0.0062455"
