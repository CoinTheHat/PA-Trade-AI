"""Tests for system-level replay backtester (generate_signal-based)."""

import asyncio
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backtest.performance_report import generate_text_report
from backtest.system_backtester import (
    SystemBacktestConfig,
    SystemBacktester,
    build_mtf_from_ltf,
    resample_ohlcv,
    validate_ohlcv_df,
)
from core.signal_engine import Signal


def _make_ltf_df(n: int = 500) -> pd.DataFrame:
    """Deterministic synthetic 15m dataset with gentle trend and volatility."""
    np.random.seed(123)
    idx = pd.date_range("2024-01-01", periods=n, freq="15min", tz="UTC")
    base = np.linspace(100, 130, n)
    wave = np.sin(np.linspace(0, 18, n)) * 0.4
    noise = np.random.normal(0, 0.08, n)
    close = base + wave + noise
    open_ = np.roll(close, 1)
    open_[0] = close[0] - 0.05
    high = np.maximum(open_, close) + np.abs(np.random.normal(0.15, 0.03, n))
    low = np.minimum(open_, close) - np.abs(np.random.normal(0.15, 0.03, n))
    volume = np.random.uniform(1000, 5000, n)
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=idx,
    )


class _FakeSignalGen:
    """Deterministic fake signal generator for replay tests."""

    def __init__(self, cooldown_bars: int = 10):
        self.cooldown_bars = cooldown_bars
        self.last_emit_len = None

    async def __call__(self, **kwargs):
        df_dict = kwargs["df_dict"]
        config = kwargs["config"]
        ltf_key = config.get("timeframes", {}).get("ltf", "15m")
        ltf_df = df_dict[ltf_key]
        cur_len = len(ltf_df)

        if cur_len < 240:
            return None
        if self.last_emit_len is not None and (cur_len - self.last_emit_len) < self.cooldown_bars:
            return None

        price = float(ltf_df["close"].iloc[-1])
        self.last_emit_len = cur_len
        stop = round(price - 0.35, 8)
        tp1 = round(price + 0.60, 8)
        tp2 = round(price + 1.20, 8)
        return Signal(
            pair=kwargs.get("config", {}).get("current_pair", "BTC/USDT"),
            direction="long",
            entry_price=round(price, 8),
            stop_loss=stop,
            take_profit=[tp1, tp2],
            risk_reward=3.43,
            confidence_score=78,
            confidence_breakdown={"base": 78},
            strategy_name="PaBreakoutRetest",
            trigger_reason="synthetic breakout-retest",
            timeframe=ltf_key,
            timestamp=datetime.now(timezone.utc),
            metadata={
                "entry_type": "market",
                "market_state": "YUKARI",
                "ai_candidate_judge": {"decision": "select", "selected_candidate_id": 0},
                "ai_trade_plan": {
                    "decision": "plan",
                    "applied": True,
                    "selected": {
                        "entry_option_id": "entry_market",
                        "sl_option_id": "sl_structural",
                        "tp_plan_option_id": "tp_rr_balanced",
                    },
                    "profile_plan": {
                        "retest_quality": "wick_reject",
                        "breakout_acceptance": "strict_close_outside",
                        "tp_style": "balanced",
                    },
                },
                "time_stop_bars": 12,
            },
            ai_analysis={
                "trade_decision": "enter",
                "ai_score": 74,
                "final_score": 76,
            },
        )


def test_build_mtf_from_ltf_resamples_correctly():
    ltf_df = _make_ltf_df(200)
    validate_ohlcv_df(ltf_df)

    mtf = resample_ohlcv(ltf_df, "1h")
    htf = resample_ohlcv(ltf_df, "4h")
    assert len(mtf) < len(ltf_df)
    assert len(htf) < len(mtf)

    df_dict = build_mtf_from_ltf(ltf_df, ltf="15m", mtf="1h", htf="4h")
    assert set(df_dict.keys()) == {"15m", "1h", "4h"}
    for df in df_dict.values():
        validate_ohlcv_df(df)


def test_system_backtester_runs_without_touching_live_path(tmp_path, sample_config):
    monkey_cwd = tmp_path
    ltf_df = _make_ltf_df(520)
    df_dict = build_mtf_from_ltf(ltf_df, ltf="15m", mtf="1h", htf="4h")

    backtester = SystemBacktester(
        replay_config=SystemBacktestConfig(
            window_size=220,
            min_bars_per_tf=20,
            max_bars_per_tf=260,
            max_holding_candles=30,
            spread_bps=1.0,
        ),
        signal_generator=_FakeSignalGen(cooldown_bars=14),
        fee_pct=0.01,
        slippage_pct=0.01,
        initial_balance=10_000,
        risk_per_trade_pct=1.0,
    )

    # Keep logs isolated to temp directory (telemetry JSONL files)
    old_cwd = None
    import os
    old_cwd = os.getcwd()
    os.chdir(monkey_cwd)
    try:
        result = asyncio.run(
            backtester.run_async(
                df_dict=df_dict,
                config=sample_config,
                risk_config=None,
                ai_config={"enabled": False},
                pair="BTC/USDT",
                result_name="SystemReplayTest",
            )
        )
    finally:
        os.chdir(old_cwd)

    assert result.total_trades > 0
    assert result.strategy_name == "SystemReplayTest"
    assert result.expectancy_per_trade != 0 or result.total_trades >= 1
    assert result.avg_mfe_r >= 0
    assert result.avg_mae_r >= 0
    assert any(t.ai_plan_applied for t in result.trades)

    report = generate_text_report(result)
    assert "Expectancy:" in report
    assert "Avg MAE:" in report
    assert "Avg MFE:" in report

    # Telemetry files should be generated by backtester helper methods
    assert (tmp_path / "logs" / "ai_trade_outcomes.jsonl").exists()
