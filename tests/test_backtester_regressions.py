"""Regression tests for recent backtester fixes."""

import asyncio
import copy
import os
import sys
import types
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from backtest.backtester import Backtester
from backtest.system_backtester import SystemBacktestConfig, SystemBacktester, build_mtf_from_ltf
from core.signal_engine import Signal


def _make_ltf_df(n: int = 260) -> pd.DataFrame:
    """Deterministic synthetic 15m dataset."""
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


class _OneShotMarketSignalGen:
    """Emit a single deterministic market-entry signal."""

    def __init__(self):
        self.emitted = False

    async def __call__(self, **kwargs):
        if self.emitted:
            return None
        self.emitted = True
        ltf_key = kwargs["config"].get("timeframes", {}).get("ltf", "15m")
        return Signal(
            pair=kwargs["config"].get("current_pair", "BTC/USDT"),
            direction="long",
            entry_price=100.0,
            stop_loss=95.0,
            take_profit=[105.0, 115.0],
            risk_reward=3.0,
            confidence_score=80,
            confidence_breakdown={"base": 80},
            strategy_name="RegressionLong",
            trigger_reason="same-bar partial then breakeven",
            timeframe=ltf_key,
            timestamp=datetime.now(timezone.utc),
            metadata={"market_entry": True},
        )


def test_system_backtester_uses_default_pa_signal_generator(monkeypatch):
    fake_module = types.ModuleType("backtest.pa_signal_generator")

    async def fake_generator(**kwargs):
        return None

    fake_module.pa_signal_generator = fake_generator
    monkeypatch.setitem(sys.modules, "backtest.pa_signal_generator", fake_module)

    backtester = SystemBacktester()

    assert backtester.signal_generator is fake_generator


def test_check_exit_handles_same_bar_tp1_then_breakeven():
    backtester = Backtester()
    trade = {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "initial_stop_loss": 95.0,
        "take_profit": [105.0, 115.0],
        "amount": 1.0,
    }
    bar = pd.Series({"open": 101.0, "high": 106.0, "low": 99.0, "close": 100.5})

    exit_price, exit_reason = backtester._check_exit(trade, bar, bars_in_trade=1, max_holding=100)

    assert exit_price == 100.0
    assert exit_reason == "breakeven"
    assert trade["partial_taken"] is True
    assert trade["stop_loss"] == 100.0


def test_check_exit_uses_existing_stop_before_same_bar_trailing_update():
    backtester = Backtester()
    trade = {
        "direction": "long",
        "entry_price": 100.0,
        "stop_loss": 100.0,
        "initial_stop_loss": 95.0,
        "take_profit": [105.0, 115.0],
        "amount": 1.0,
        "partial_taken": True,
        "breakeven_moved": True,
    }
    bar = pd.Series({"open": 101.0, "high": 110.0, "low": 99.0, "close": 104.0})

    exit_price, exit_reason = backtester._check_exit(trade, bar, bars_in_trade=5, max_holding=100)

    assert exit_price == 100.0
    assert exit_reason == "breakeven"
    assert trade["stop_loss"] == 100.0


def test_system_replay_realizes_partial_profit_on_same_bar_breakeven(tmp_path, sample_config):
    ltf_df = _make_ltf_df(260)
    fill_idx = 221
    ltf_df.iloc[fill_idx, ltf_df.columns.get_loc("open")] = 100.0
    ltf_df.iloc[fill_idx, ltf_df.columns.get_loc("high")] = 106.0
    ltf_df.iloc[fill_idx, ltf_df.columns.get_loc("low")] = 99.0
    ltf_df.iloc[fill_idx, ltf_df.columns.get_loc("close")] = 100.5
    df_dict = build_mtf_from_ltf(ltf_df, ltf="15m", mtf="1h", htf="4h")

    backtester = SystemBacktester(
        replay_config=SystemBacktestConfig(
            window_size=220,
            min_bars_per_tf=20,
            max_bars_per_tf=260,
            max_holding_candles=20,
            signal_check_every_n=1,
            entry_latency_bars=1,
            spread_bps=0.0,
        ),
        signal_generator=_OneShotMarketSignalGen(),
        fee_pct=0.0,
        slippage_pct=0.0,
        initial_balance=10_000,
        risk_per_trade_pct=1.0,
    )

    config = copy.deepcopy(sample_config)
    old_cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        result = asyncio.run(
            backtester.run_async(
                df_dict=df_dict,
                config=config,
                risk_config=None,
                ai_config={"enabled": False},
                pair="BTC/USDT",
                result_name="RegressionReplay",
            )
        )
    finally:
        os.chdir(old_cwd)

    assert result.total_trades == 1
    trade = result.trades[0]
    assert trade.exit_reason == "breakeven"
    assert trade.exit_price == 100.0
    # PnL = 1/3 partial @ TP1 profit only (2/3 exits at BE = 0 profit)
    # risk=100 (1% of 10k), amount=20, partial=6.67 @ +5 = 33.33
    assert abs(trade.pnl - 33.3333) < 0.01
