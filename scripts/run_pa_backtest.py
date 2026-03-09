#!/usr/bin/env python3
"""
Fetch historical OHLCV from exchange and run PA Engine backtest.

Usage:
    python scripts/run_pa_backtest.py --pair BTC/USDT --days 90
    python scripts/run_pa_backtest.py --pair ETH/USDT --days 60 --ltf 15m
    python scripts/run_pa_backtest.py --pair BTC/USDT --days 30 --save-data
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import ccxt
import pandas as pd

from backtest.system_backtester import (
    SystemBacktestConfig,
    SystemBacktester,
    build_mtf_from_ltf,
    validate_ohlcv_df,
)
from backtest.pa_signal_generator import pa_signal_generator
from backtest.performance_report import generate_text_report, generate_plotly_report
from core.utils import load_json_config


def fetch_ohlcv(
    pair: str,
    timeframe: str = "15m",
    days: int = 90,
    exchange_id: str = "binance",
) -> pd.DataFrame:
    """Fetch historical OHLCV data with pagination.

    Uses public API (no keys needed).
    """
    exchange_class = getattr(ccxt, exchange_id)
    exchange = exchange_class({"enableRateLimit": True})

    tf_minutes = {
        "1m": 1, "5m": 5, "15m": 15, "30m": 30,
        "1h": 60, "4h": 240, "1d": 1440,
    }
    minutes = tf_minutes.get(timeframe, 15)
    candles_per_day = 1440 // minutes
    total_candles = candles_per_day * days
    limit_per_call = 1000  # most exchanges support 1000

    since = exchange.milliseconds() - (days * 24 * 60 * 60 * 1000)
    all_data = []

    print(f"Fetching {total_candles} candles of {pair} {timeframe} ({days} days)...")

    while len(all_data) < total_candles:
        try:
            ohlcv = exchange.fetch_ohlcv(pair, timeframe, since=since, limit=limit_per_call)
        except Exception as e:
            print(f"  Fetch error: {e}, retrying in 5s...")
            time.sleep(5)
            continue

        if not ohlcv:
            break

        all_data.extend(ohlcv)
        since = ohlcv[-1][0] + 1  # next ms after last candle
        fetched = len(all_data)
        pct = min(100, fetched / total_candles * 100)
        print(f"  {fetched}/{total_candles} candles ({pct:.0f}%)")

        if len(ohlcv) < limit_per_call:
            break  # no more data

        time.sleep(exchange.rateLimit / 1000)  # respect rate limit

    df = pd.DataFrame(all_data, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df = df.set_index("timestamp")
    df = df[~df.index.duplicated(keep="first")]
    df = df.sort_index()

    print(f"Total: {len(df)} candles, {df.index[0]} to {df.index[-1]}")
    return df


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="PA Engine backtest with live data fetch")
    p.add_argument("--pair", default="BTC/USDT", help="Trading pair (default: BTC/USDT)")
    p.add_argument("--days", type=int, default=90, help="Days of history (default: 90)")
    p.add_argument("--ltf", default="15m", help="LTF timeframe (default: 15m)")
    p.add_argument("--mtf", default="1h", help="MTF timeframe (default: 1h)")
    p.add_argument("--htf", default="4h", help="HTF timeframe (default: 4h)")
    p.add_argument("--exchange", default="binance", help="Exchange for data (default: binance)")
    p.add_argument("--balance", type=float, default=10000, help="Initial balance (default: 10000)")
    p.add_argument("--risk-pct", type=float, default=1.0, help="Risk per trade %% (default: 1.0)")
    p.add_argument("--fee-pct", type=float, default=0.06, help="Fee per side %% (default: 0.06)")
    p.add_argument("--save-data", action="store_true", help="Save fetched OHLCV to CSV")
    p.add_argument("--load-data", default=None, help="Load OHLCV from CSV instead of fetching")
    p.add_argument("--quiet", action="store_true", help="Suppress strategy logs")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    if args.quiet:
        logging.getLogger().setLevel(logging.WARNING)
        for name in [
            "core.signal_engine", "core.pa_engine", "core.market_structure",
            "core.fvg_detector", "core.order_block", "core.liquidity",
            "strategies",
        ]:
            logging.getLogger(name).setLevel(logging.WARNING)

    # 1. Get data
    if args.load_data:
        print(f"Loading data from {args.load_data}...")
        from backtest.system_backtester import load_ohlcv_file
        ltf_df = load_ohlcv_file(args.load_data)
    else:
        ltf_df = fetch_ohlcv(
            pair=args.pair,
            timeframe=args.ltf,
            days=args.days,
            exchange_id=args.exchange,
        )

    if args.save_data:
        out_path = f"data/{args.pair.replace('/', '_')}_{args.ltf}_{args.days}d.csv"
        Path("data").mkdir(exist_ok=True)
        ltf_df.to_csv(out_path)
        print(f"Data saved to {out_path}")

    # 2. Build multi-TF from LTF
    print(f"Resampling {args.ltf} -> {args.mtf} + {args.htf}...")
    df_dict = build_mtf_from_ltf(ltf_df, ltf=args.ltf, mtf=args.mtf, htf=args.htf)
    for tf, df in df_dict.items():
        print(f"  {tf}: {len(df)} bars")

    # 3. Config
    config_path = PROJECT_ROOT / "config" / "config.json"
    risk_config_path = PROJECT_ROOT / "config" / "risk_config.json"
    config = load_json_config(str(config_path))
    risk_config = load_json_config(str(risk_config_path))
    config["timeframes"] = {"htf": args.htf, "mtf": args.mtf, "ltf": args.ltf}
    config["market_type"] = "crypto"
    config["decision_mode"] = "pa_engine"

    # BTC 4H for altcoin correlation filter (parity with live scan_pair)
    pair_norm = args.pair.replace("/", "").upper()
    if pair_norm not in ("BTCUSDT", "BTCUSD"):
        print("Fetching BTC/USDT 4h for correlation filter...")
        btc_4h_df = fetch_ohlcv("BTC/USDT", "4h", days=args.days + 30)
        config["_btc_4h_df"] = btc_4h_df
        print(f"  BTC 4h: {len(btc_4h_df)} bars")

    # 4. Run backtest
    print(f"\nRunning PA Engine backtest on {args.pair}...")
    print(f"  Balance: {args.balance} USDT | Risk: {args.risk_pct}% | Fee: {args.fee_pct}%")
    print(f"  Hierarchy: {args.htf}/{args.mtf}/{args.ltf}\n")

    replay_cfg = SystemBacktestConfig(
        window_size=220,
        max_holding_candles=100,
        spread_bps=2.0,
    )
    backtester = SystemBacktester(
        slippage_pct=0.05,
        fee_pct=args.fee_pct,
        initial_balance=args.balance,
        risk_per_trade_pct=args.risk_pct,
        replay_config=replay_cfg,
        signal_generator=pa_signal_generator,
    )

    result = backtester.run(
        df_dict=df_dict,
        config=config,
        risk_config=risk_config,
        ai_config={"enabled": False},
        pair=args.pair,
        result_name="PA Engine Backtest",
    )

    # 5. Report
    print(generate_text_report(result))

    report_path = generate_plotly_report(
        result,
        output_html=f"logs/backtest_{args.pair.replace('/', '_')}_{args.days}d.html",
    )
    if report_path:
        print(f"\nInteractive report: {report_path}")

    if result.trades:
        print(f"\nTrade log: logs/ai_trade_outcomes.jsonl")


if __name__ == "__main__":
    main()
