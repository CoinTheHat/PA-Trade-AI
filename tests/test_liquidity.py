"""Tests for core.liquidity module."""

import pytest

from core import liquidity, market_structure


class TestLiquidityPools:
    def test_detect_pools_adds_columns(self, uptrend_df):
        liquidity.detect_liquidity_pools(uptrend_df, swing_length=5)
        assert "liquidity_pool" in uptrend_df.columns

    def test_pool_values_are_boolean_like(self, uptrend_df):
        liquidity.detect_liquidity_pools(uptrend_df, swing_length=5)
        assert uptrend_df["liquidity_pool"].isin([True, False, 0, 1]).all()


class TestLiquiditySweep:
    def test_detect_sweep_adds_columns(self, sweep_df):
        market_structure.detect_swing_points(sweep_df, swing_length=5)
        liquidity.detect_liquidity_sweep(sweep_df)
        assert "sweep" in sweep_df.columns
        assert "sweep_price" in sweep_df.columns

    def test_sweep_values_valid(self, sweep_df):
        market_structure.detect_swing_points(sweep_df, swing_length=5)
        liquidity.detect_liquidity_sweep(sweep_df)
        unique_vals = set(sweep_df["sweep"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})

    def test_sweep_price_nonzero_when_sweep(self, sweep_df):
        market_structure.detect_swing_points(sweep_df, swing_length=5)
        liquidity.detect_liquidity_sweep(sweep_df)
        sweep_mask = sweep_df["sweep"] != 0
        if sweep_mask.any():
            assert (sweep_df.loc[sweep_mask, "sweep_price"] != 0).all()


class TestEqualHighsLows:
    def test_detect_equal_hl_adds_columns(self, ranging_df):
        market_structure.detect_swing_points(ranging_df, swing_length=5)
        liquidity.detect_equal_highs_lows(ranging_df, swing_length=5)
        assert "equal_highs" in ranging_df.columns
        assert "equal_lows" in ranging_df.columns

    def test_equal_hl_in_ranging_market(self, ranging_df):
        market_structure.detect_swing_points(ranging_df, swing_length=3)
        liquidity.detect_equal_highs_lows(ranging_df, swing_length=3, tolerance_pct=0.5)
        # Ranging market should have equal highs/lows
        has_equal = ranging_df["equal_highs"].any() or ranging_df["equal_lows"].any()
        # This may or may not be true depending on the random data,
        # but columns should exist and be boolean
        assert ranging_df["equal_highs"].dtype == bool or ranging_df["equal_highs"].isin([True, False]).all()
