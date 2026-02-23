"""Tests for core.risk_manager module."""

import pytest

from core.risk_manager import (
    calculate_position_size,
    calculate_rr,
    calculate_liquidation_price,
    validate_trade,
)


class TestPositionSize:
    def test_basic_calculation(self):
        size = calculate_position_size(
            account_balance=10000, risk_pct=1.0, entry_price=100, stop_loss=95, leverage=1
        )
        # Risk = 1% of 10000 = 100 USDT
        # SL distance = 100 - 95 = 5
        # Size = 100 / 5 = 20 units
        assert abs(size - 20.0) < 0.01

    def test_with_leverage(self):
        size = calculate_position_size(
            account_balance=10000, risk_pct=1.0, entry_price=100, stop_loss=95, leverage=5
        )
        # With leverage, position can be larger
        assert size > 0

    def test_zero_risk_distance(self):
        size = calculate_position_size(
            account_balance=10000, risk_pct=1.0, entry_price=100, stop_loss=100, leverage=1
        )
        assert size == 0.0

    def test_short_position(self):
        size = calculate_position_size(
            account_balance=10000, risk_pct=1.0, entry_price=100, stop_loss=105, leverage=1
        )
        # SL distance = abs(100 - 105) = 5
        assert size > 0


class TestRiskReward:
    def test_long_rr(self):
        rr = calculate_rr(entry_price=100, stop_loss=95, take_profit=115)
        # Risk = 5, Reward = 15, RR = 3.0
        assert abs(rr - 3.0) < 0.01

    def test_short_rr(self):
        rr = calculate_rr(entry_price=100, stop_loss=105, take_profit=85)
        # Risk = 5, Reward = 15, RR = 3.0
        assert abs(rr - 3.0) < 0.01

    def test_zero_risk(self):
        rr = calculate_rr(entry_price=100, stop_loss=100, take_profit=110)
        assert rr == 0.0

    def test_1r_trade(self):
        rr = calculate_rr(entry_price=100, stop_loss=95, take_profit=105)
        assert abs(rr - 1.0) < 0.01


class TestLiquidationPrice:
    def test_long_liquidation(self):
        liq = calculate_liquidation_price(entry_price=100, leverage=10, direction="long")
        assert liq < 100
        assert liq > 0

    def test_short_liquidation(self):
        liq = calculate_liquidation_price(entry_price=100, leverage=10, direction="short")
        assert liq > 100

    def test_higher_leverage_closer_liquidation(self):
        liq_5x = calculate_liquidation_price(entry_price=100, leverage=5, direction="long")
        liq_20x = calculate_liquidation_price(entry_price=100, leverage=20, direction="long")
        # 20x liquidation should be closer to entry than 5x
        assert abs(100 - liq_20x) < abs(100 - liq_5x)


class TestValidateTrade:
    def test_valid_trade(self, sample_risk_config):
        result = validate_trade(
            entry_price=100,
            stop_loss=95,
            take_profit=115,
            account_balance=10000,
            open_trades=0,
            daily_pnl_pct=0,
            current_drawdown_pct=0,
            risk_config=sample_risk_config,
        )
        assert result.is_valid
        assert result.position_size > 0

    def test_too_many_open_trades(self, sample_risk_config):
        result = validate_trade(
            entry_price=100,
            stop_loss=95,
            take_profit=115,
            account_balance=10000,
            open_trades=10,  # exceeds max
            daily_pnl_pct=0,
            current_drawdown_pct=0,
            risk_config=sample_risk_config,
        )
        assert not result.is_valid
        assert any("open" in r.lower() or "trade" in r.lower() for r in result.rejection_reasons)

    def test_daily_loss_exceeded(self, sample_risk_config):
        result = validate_trade(
            entry_price=100,
            stop_loss=95,
            take_profit=115,
            account_balance=10000,
            open_trades=0,
            daily_pnl_pct=-5.0,  # exceeds 3% limit
            current_drawdown_pct=0,
            risk_config=sample_risk_config,
        )
        assert not result.is_valid

    def test_low_rr_rejected(self, sample_risk_config):
        result = validate_trade(
            entry_price=100,
            stop_loss=95,
            take_profit=101,  # RR < 2.0
            account_balance=10000,
            open_trades=0,
            daily_pnl_pct=0,
            current_drawdown_pct=0,
            risk_config=sample_risk_config,
        )
        assert not result.is_valid
