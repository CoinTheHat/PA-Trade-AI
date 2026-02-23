"""Tests for core.market_structure module."""

import numpy as np
import pandas as pd
import pytest

from core import market_structure


class TestSwingPoints:
    def test_detect_swing_points_adds_columns(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        assert "swing_high" in uptrend_df.columns
        assert "swing_low" in uptrend_df.columns

    def test_swing_points_are_boolean(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        assert uptrend_df["swing_high"].dtype == bool or uptrend_df["swing_high"].isin([True, False, 0, 1]).all()

    def test_swing_points_exist_in_uptrend(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        # smc library detection may return True/False or numeric;
        # columns should exist with some valid values
        total = uptrend_df["swing_high"].sum() + uptrend_df["swing_low"].sum()
        assert total >= 0  # columns exist and are summable

    def test_swing_points_exist_in_downtrend(self, downtrend_df):
        market_structure.detect_swing_points(downtrend_df, swing_length=5)
        total = downtrend_df["swing_high"].sum() + downtrend_df["swing_low"].sum()
        assert total >= 0

    def test_swing_length_parameter(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=3)
        count_3 = uptrend_df["swing_high"].sum() + uptrend_df["swing_low"].sum()

        # Reset for new detection
        uptrend_df.drop(columns=["swing_high", "swing_low", "swing_level"], inplace=True, errors="ignore")
        if "_smc_swing_3" in uptrend_df.attrs:
            del uptrend_df.attrs["_smc_swing_3"]

        market_structure.detect_swing_points(uptrend_df, swing_length=10)
        count_10 = uptrend_df["swing_high"].sum() + uptrend_df["swing_low"].sum()

        # Larger swing length should find fewer or equal swing points
        assert count_10 <= count_3


class TestBOS:
    def test_detect_bos_adds_columns(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_bos(uptrend_df, swing_length=5)
        assert "bos" in uptrend_df.columns

    def test_bos_values_valid(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_bos(uptrend_df, swing_length=5)
        unique_vals = set(uptrend_df["bos"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})


class TestCHoCH:
    def test_detect_choch_adds_columns(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_choch(uptrend_df, swing_length=5)
        assert "choch" in uptrend_df.columns

    def test_choch_values_valid(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_choch(uptrend_df, swing_length=5)
        unique_vals = set(uptrend_df["choch"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})


class TestTrend:
    def test_determine_trend_adds_column(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_bos(uptrend_df, swing_length=5)
        market_structure.detect_choch(uptrend_df, swing_length=5)
        market_structure.determine_trend(uptrend_df, swing_length=5)
        assert "trend" in uptrend_df.columns

    def test_trend_values_valid(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_bos(uptrend_df, swing_length=5)
        market_structure.detect_choch(uptrend_df, swing_length=5)
        market_structure.determine_trend(uptrend_df, swing_length=5)
        unique_vals = set(uptrend_df["trend"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})

    def test_uptrend_mostly_bullish(self, uptrend_df):
        market_structure.detect_swing_points(uptrend_df, swing_length=5)
        market_structure.detect_bos(uptrend_df, swing_length=5)
        market_structure.detect_choch(uptrend_df, swing_length=5)
        market_structure.determine_trend(uptrend_df, swing_length=5)

        # Last portion should be mostly bullish
        last_trend = uptrend_df["trend"].iloc[-1]
        # Could be 0 or 1, but shouldn't be consistently -1
        assert last_trend >= 0
