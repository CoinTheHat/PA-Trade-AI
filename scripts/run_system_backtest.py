#!/usr/bin/env python3
"""Run full-system replay backtest from local OHLCV file (CSV/Parquet)."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backtest.performance_report import generate_text_report
from backtest.system_backtester import (
    SystemBacktestConfig,
    SystemBacktester,
    build_mtf_from_ltf,
    load_ohlcv_file,
)
from core.utils import load_json_config


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="System replay backtest (generate_signal-based)")
    p.add_argument("--ltf-file", required=True, help="Path to 15m OHLCV CSV/Parquet")
    p.add_argument("--pair", default="BTC/USDT", help="Pair label for reports")
    p.add_argument("--config", default="config/config.json", help="Main config path")
    p.add_argument("--risk-config", default="config/risk_config.json", help="Risk config path")
    p.add_argument("--result-name", default="SystemReplay", help="Result strategy name label")
    p.add_argument("--start", default=None, help="UTC start datetime (inclusive)")
    p.add_argument("--end", default=None, help="UTC end datetime (inclusive)")
    p.add_argument("--fee-pct", type=float, default=0.06, help="Per-side fee percent")
    p.add_argument("--slippage-pct", type=float, default=0.05, help="Slippage percent")
    p.add_argument("--spread-bps", type=float, default=2.0, help="Spread proxy in bps")
    p.add_argument("--window-size", type=int, default=220)
    p.add_argument("--max-holding", type=int, default=100)
    p.add_argument("--ai-mode", choices=["off", "judge", "judge_planner", "full"], default="judge_planner")
    p.add_argument("--quiet", action="store_true", help="Reduce noisy strategy logs during replay")
    return p.parse_args()


def _resolve_ai_mode(base_ai: dict, mode: str) -> dict:
    ai = dict(base_ai or {})
    if mode == "off":
        ai["enabled"] = False
        return ai
    ai["enabled"] = True
    ai["ai_first_enabled"] = mode == "full"
    ai["candidate_judge_enabled"] = True
    ai["trade_planner_enabled"] = mode in ("judge_planner", "full")
    ai["post_signal_scoring_enabled"] = True
    ai["post_signal_veto_enabled"] = True
    ai["commentary_enabled"] = False
    return ai


def main() -> None:
    args = _parse_args()

    if args.quiet:
        logging.getLogger().setLevel(logging.WARNING)
        for name in [
            "core.signal_engine",
            "strategies.pa_fakey",
            "strategies.pa_pullback_confirmation",
            "strategies.pa_breakout_retest",
            "strategies.pa_fvg_continuation",
            "strategies.pa_qml",
            "strategies.po3_forex",
            "strategies.po3_crypto",
        ]:
            lg = logging.getLogger(name)
            lg.setLevel(logging.WARNING)
            for h in lg.handlers:
                h.setLevel(logging.WARNING)

    config = load_json_config(args.config)
    risk_config = load_json_config(args.risk_config)
    config.setdefault("timeframes", {"htf": "4h", "mtf": "1h", "ltf": "15m"})

    ltf_df = load_ohlcv_file(args.ltf_file)
    if args.start:
        ltf_df = ltf_df[ltf_df.index >= args.start]
    if args.end:
        ltf_df = ltf_df[ltf_df.index <= args.end]
    if ltf_df.empty:
        raise SystemExit("No rows after start/end filtering")

    tf_cfg = config["timeframes"]
    df_dict = build_mtf_from_ltf(
        ltf_df=ltf_df,
        ltf=tf_cfg.get("ltf", "15m"),
        mtf=tf_cfg.get("mtf", "1h"),
        htf=tf_cfg.get("htf", "4h"),
    )

    ai_config = _resolve_ai_mode(config.get("ai", {}), args.ai_mode)
    replay_cfg = SystemBacktestConfig(
        window_size=args.window_size,
        max_holding_candles=args.max_holding,
        spread_bps=args.spread_bps,
    )
    backtester = SystemBacktester(
        slippage_pct=args.slippage_pct,
        fee_pct=args.fee_pct,
        replay_config=replay_cfg,
    )

    result = backtester.run(
        df_dict=df_dict,
        config=config,
        risk_config=risk_config,
        ai_config=ai_config,
        pair=args.pair,
        result_name=args.result_name,
    )
    print(generate_text_report(result))
    print("AI decision telemetry: logs/ai_decisions.jsonl")
    print("Trade outcome telemetry: logs/ai_trade_outcomes.jsonl")


if __name__ == "__main__":
    main()
