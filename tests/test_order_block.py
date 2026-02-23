"""Tests for core.order_block module."""

import pytest

from core import order_block


class TestDetectOrderBlocks:
    def test_detect_ob_adds_columns(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        assert "ob" in uptrend_df.columns
        assert "ob_top" in uptrend_df.columns
        assert "ob_bottom" in uptrend_df.columns

    def test_ob_values_valid(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        unique_vals = set(uptrend_df["ob"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})

    def test_ob_top_gte_bottom(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        ob_mask = uptrend_df["ob"] != 0
        if ob_mask.any():
            rows = uptrend_df[ob_mask]
            assert (rows["ob_top"] >= rows["ob_bottom"]).all()


class TestOBMitigation:
    def test_check_ob_mitigation_adds_column(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        order_block.check_ob_mitigation(uptrend_df)
        assert "ob_mitigated" in uptrend_df.columns


class TestGetActiveOBs:
    def test_returns_list(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        order_block.check_ob_mitigation(uptrend_df)
        result = order_block.get_active_obs(uptrend_df, lookback=100)
        assert isinstance(result, list)

    def test_active_obs_have_required_keys(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        order_block.check_ob_mitigation(uptrend_df)
        result = order_block.get_active_obs(uptrend_df, lookback=100)
        if result:
            ob = result[0]
            assert "top" in ob
            assert "bottom" in ob
            assert "direction" in ob
            assert "strength" in ob


class TestBreakerBlocks:
    def test_detect_breaker_adds_columns(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        order_block.check_ob_mitigation(uptrend_df)
        order_block.detect_breaker_blocks(uptrend_df)
        assert "breaker" in uptrend_df.columns

    def test_breaker_values_valid(self, uptrend_df):
        order_block.detect_order_blocks(uptrend_df, swing_length=5)
        order_block.check_ob_mitigation(uptrend_df)
        order_block.detect_breaker_blocks(uptrend_df)
        unique_vals = set(uptrend_df["breaker"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})
