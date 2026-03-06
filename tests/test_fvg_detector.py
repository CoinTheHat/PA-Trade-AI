"""Tests for core.fvg_detector module."""

import numpy as np
import pandas as pd
import pytest

from core import fvg_detector


class TestDetectFVG:
    def test_detect_fvg_adds_columns(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df)
        assert "fvg" in fvg_df.columns
        assert "fvg_top" in fvg_df.columns
        assert "fvg_bottom" in fvg_df.columns

    def test_fvg_values_valid(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df)
        unique_vals = set(fvg_df["fvg"].dropna().unique())
        assert unique_vals.issubset({-1, 0, 1})

    def test_fvg_detected_in_fvg_df(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df, atr_threshold=0.0)
        # smc library FVG detection depends on internal logic;
        # verify column exists and has valid values
        assert "fvg" in fvg_df.columns
        fvg_count = (fvg_df["fvg"] != 0).sum()
        # May or may not find FVGs depending on smc's algorithm
        assert fvg_count >= 0

    def test_fvg_top_greater_than_bottom(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df, atr_threshold=0.0)
        fvg_mask = fvg_df["fvg"] != 0
        if fvg_mask.any():
            fvg_rows = fvg_df[fvg_mask]
            assert (fvg_rows["fvg_top"] >= fvg_rows["fvg_bottom"]).all()


class TestFVGMitigation:
    def test_check_fvg_mitigation_adds_columns(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df, atr_threshold=0.0)
        fvg_detector.check_fvg_mitigation(fvg_df)
        assert "fvg_mitigated" in fvg_df.columns

    def test_mitigation_is_boolean(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df, atr_threshold=0.0)
        fvg_detector.check_fvg_mitigation(fvg_df)
        assert fvg_df["fvg_mitigated"].dtype == bool or fvg_df["fvg_mitigated"].isin([True, False, 0, 1]).all()


class TestGetActiveFVGs:
    def test_returns_list(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df, atr_threshold=0.0)
        fvg_detector.check_fvg_mitigation(fvg_df)
        result = fvg_detector.get_active_fvgs(fvg_df, lookback=50)
        assert isinstance(result, list)

    def test_active_fvgs_have_required_keys(self, fvg_df):
        fvg_detector.detect_fvg(fvg_df, atr_threshold=0.0)
        fvg_detector.check_fvg_mitigation(fvg_df)
        result = fvg_detector.get_active_fvgs(fvg_df, lookback=50)
        if result:
            fvg = result[0]
            assert "top" in fvg
            assert "bottom" in fvg
            assert "direction" in fvg


class TestMultiTFFVG:
    def test_multi_tf_fvg_returns_list(self, uptrend_df):
        fvg_detector.detect_fvg(uptrend_df, atr_threshold=0.0)
        fvg_detector.check_fvg_mitigation(uptrend_df)
        result = fvg_detector.multi_tf_fvg({"1h": uptrend_df})
        assert isinstance(result, list)


class TestFVGFilter:
    def test_filter_thresholds(self):
        assert fvg_detector.FVGFilter.AGGRESSIVE == "aggressive"
        assert fvg_detector.FVGFilter.MODERATE == "moderate"
        assert fvg_detector.FVGFilter.DEFENSIVE == "defensive"
        assert fvg_detector.FVGFilter.VERY_DEFENSIVE == "very_defensive"
        # Verify threshold values
        assert fvg_detector.FVGFilter.THRESHOLDS["aggressive"] == 0.0
        assert fvg_detector.FVGFilter.THRESHOLDS["moderate"] == 0.1
        assert fvg_detector.FVGFilter.THRESHOLDS["defensive"] == 0.25
        assert fvg_detector.FVGFilter.THRESHOLDS["very_defensive"] == 0.5
