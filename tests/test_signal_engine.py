"""Tests for core.signal_engine module."""

import pytest

from core.signal_engine import run_core_analysis, load_strategy, Signal


class TestRunCoreAnalysis:
    def test_enriches_dataframe(self, uptrend_df):
        result = run_core_analysis(uptrend_df, swing_length=5)
        # Should add all core columns
        assert "swing_high" in result.columns
        assert "swing_low" in result.columns
        assert "bos" in result.columns
        assert "choch" in result.columns
        assert "trend" in result.columns
        assert "fvg" in result.columns
        assert "ob" in result.columns
        assert "sweep" in result.columns
        assert "kill_zone" in result.columns

    def test_returns_same_dataframe(self, uptrend_df):
        result = run_core_analysis(uptrend_df, swing_length=5)
        assert result is uptrend_df

    def test_works_with_different_swing_lengths(self, uptrend_df):
        run_core_analysis(uptrend_df, swing_length=3)
        assert "trend" in uptrend_df.columns


class TestLoadStrategy:
    def test_load_default_strategy(self):
        strategy = load_strategy("sweep_mss_fvg")
        assert strategy is not None
        assert strategy.name == "SweepMssFvg"

    def test_load_legacy_name(self):
        strategy = load_strategy("liquidity_sweep_bos_fvg")
        assert strategy is not None
        assert strategy.name == "SweepMssFvg"

    def test_strategy_has_required_methods(self):
        strategy = load_strategy("sweep_mss_fvg")
        assert hasattr(strategy, "analyze")
        assert hasattr(strategy, "get_entry")
        assert hasattr(strategy, "get_exit")
        assert hasattr(strategy, "get_config")

    def test_load_all_strategies(self):
        names = [
            "pa_fakey",
            "pa_pullback_confirmation",
            "pa_breakout_retest",
            "pa_fvg_continuation",
            "pa_qml",
            "pa_po3",
            "sweep_mss_fvg",
            "unicorn_model",
            "power_of_three",
            "silver_bullet",
            "ob_fvg_confluence",
        ]
        for name in names:
            strategy = load_strategy(name)
            assert strategy is not None
            assert hasattr(strategy, "analyze")

    def test_invalid_strategy_raises(self):
        with pytest.raises(ImportError):
            load_strategy("nonexistent_strategy_xyz")

    def test_strategy_config_has_keys(self):
        strategy = load_strategy("sweep_mss_fvg")
        config = strategy.get_config()
        assert isinstance(config, dict)
        assert "sweep_lookback" in config
        assert "min_rr" in config


class TestSignalDataclass:
    def test_signal_creation(self):
        from datetime import datetime, timezone

        signal = Signal(
            pair="BTC/USDT",
            direction="long",
            entry_price=50000.0,
            stop_loss=49000.0,
            take_profit=[51000.0, 52000.0, 53000.0],
            risk_reward=3.0,
            confidence_score=75,
            confidence_breakdown={"trend": 25, "fvg": 10},
            strategy_name="TestStrategy",
            trigger_reason="Test reason",
            timeframe="15m",
            timestamp=datetime.now(timezone.utc),
        )
        assert signal.pair == "BTC/USDT"
        assert signal.direction == "long"
        assert not signal.user_approved
        assert signal.ai_analysis is None

    def test_signal_defaults(self):
        from datetime import datetime, timezone

        signal = Signal(
            pair="ETH/USDT",
            direction="short",
            entry_price=3000.0,
            stop_loss=3100.0,
            take_profit=[2900.0],
            risk_reward=1.0,
            confidence_score=60,
            confidence_breakdown={},
            strategy_name="Test",
            trigger_reason="Test",
            timeframe="1h",
            timestamp=datetime.now(timezone.utc),
        )
        assert signal.user_leverage is None
        assert signal.user_amount is None
        assert signal.metadata == {}
