#!/usr/bin/env python3
"""
Backtest a single PA Engine concept in isolation.

Usage:
    python scripts/run_concept_backtest.py --concept dragon_fruit --pair BTC/USDT --days 90
    python scripts/run_concept_backtest.py --concept ob_retest --load-data data/BTC_USDT_15m_90d.csv
    python scripts/run_concept_backtest.py --concept all --pair BTC/USDT --days 90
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

import pandas as pd

from backtest.system_backtester import (
    SystemBacktestConfig,
    SystemBacktester,
    build_mtf_from_ltf,
)
from backtest.pa_signal_generator import pa_signal_generator, make_concept_generator
from backtest.performance_report import generate_text_report, generate_plotly_report
from core.utils import load_json_config


ALL_CONCEPTS = [
    "ob_retest",
    "liq_sweep_reversal",
    "po3_amd",
]

# Devre dışı (referans):
# "ftr_retest" — FTR detector broken, concept removed
# "range_bounce" — poi_edge'e alias'tı, poi_edge devre dışı
# "fvg_poi_anchored" — düşük performans (80% BE trap), devre dışı
# "dragon_fruit", "qml_pattern", "ote_retest", "breaker_retest", "tt3", "failure_swing"


def fetch_ohlcv(pair: str, timeframe: str, days: int, exchange_id: str = "binance") -> pd.DataFrame:
    import ccxt
    exchange_class = getattr(ccxt, exchange_id)
    exchange = exchange_class({"enableRateLimit": True})

    tf_minutes = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}
    minutes = tf_minutes.get(timeframe, 15)
    total_candles = (1440 // minutes) * days
    since = exchange.milliseconds() - (days * 24 * 60 * 60 * 1000)
    all_data = []

    print(f"Fetching {total_candles} candles of {pair} {timeframe} ({days} days)...")
    while len(all_data) < total_candles:
        try:
            ohlcv = exchange.fetch_ohlcv(pair, timeframe, since=since, limit=1000)
        except Exception as e:
            print(f"  Fetch error: {e}, retrying in 5s...")
            time.sleep(5)
            continue
        if not ohlcv:
            break
        all_data.extend(ohlcv)
        since = ohlcv[-1][0] + 1
        pct = min(100, len(all_data) / total_candles * 100)
        print(f"  {len(all_data)}/{total_candles} ({pct:.0f}%)")
        if len(ohlcv) < 1000:
            break
        time.sleep(exchange.rateLimit / 1000)

    df = pd.DataFrame(all_data, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    df = df.set_index("timestamp").pipe(lambda d: d[~d.index.duplicated(keep="first")]).sort_index()
    print(f"Total: {len(df)} candles, {df.index[0]} to {df.index[-1]}")
    return df


def run_single_concept(
    concept: str, df_dict: dict, config: dict, risk_config: dict,
    args: argparse.Namespace,
) -> dict:
    """Run backtest for a single concept and return summary dict."""
    print(f"\n{'='*60}")
    print(f"  CONCEPT: {concept}")
    print(f"{'='*60}")

    sig_gen = make_concept_generator(concept)

    replay_cfg = SystemBacktestConfig(
        window_size=672,
        max_holding_candles=100,
        spread_bps=2.0,
        signal_check_every_n=1,  # her bar kontrol et (zone touch miss önleme)
    )
    backtester = SystemBacktester(
        slippage_pct=0.05,
        fee_pct=args.fee_pct,
        initial_balance=args.balance,
        risk_per_trade_pct=args.risk_pct,
        replay_config=replay_cfg,
        signal_generator=sig_gen,
    )

    result = backtester.run(
        df_dict=df_dict,
        config=config,
        risk_config=risk_config,
        ai_config={"enabled": False},
        pair=args.pair,
        result_name=f"PA ({concept})",
    )

    print(generate_text_report(result))

    report_path = generate_plotly_report(
        result,
        output_html=f"logs/bt_{concept}_{args.pair.replace('/', '_')}.html",
    )
    if report_path:
        print(f"Chart: {report_path}")

    # Summary dict
    wins = sum(1 for t in result.trades if t.pnl > 0)
    losses = sum(1 for t in result.trades if t.pnl <= 0)
    avg_mfe = sum(t.mfe_r for t in result.trades) / len(result.trades) if result.trades else 0
    avg_mae = sum(t.mae_r for t in result.trades) / len(result.trades) if result.trades else 0
    avg_bars = sum(t.bars_held for t in result.trades) / len(result.trades) if result.trades else 0

    return {
        "concept": concept,
        "trades": result.total_trades,
        "wins": wins,
        "losses": losses,
        "win_rate": result.win_rate,
        "pnl_pct": result.total_pnl_pct,
        "profit_factor": result.profit_factor,
        "avg_rr": result.avg_rr,
        "max_dd": result.max_drawdown_pct,
        "avg_mfe_r": round(avg_mfe, 2),
        "avg_mae_r": round(avg_mae, 2),
        "avg_bars": round(avg_bars, 1),
        "sharpe": result.sharpe_ratio,
    }


def print_comparison_table(summaries: list[dict]) -> None:
    """Print a formatted comparison table of all concepts."""
    if not summaries:
        return
    print(f"\n{'='*100}")
    print(f"  CONCEPT COMPARISON TABLE — {len(summaries)} concepts")
    print(f"{'='*100}")
    header = (
        f"{'Concept':<22} {'Trades':>6} {'W/L':>7} {'WR%':>6} {'PnL%':>8} "
        f"{'PF':>6} {'AvgRR':>6} {'MaxDD':>7} {'MFE_R':>6} {'MAE_R':>6} {'Bars':>5}"
    )
    print(header)
    print("-" * 100)

    for s in sorted(summaries, key=lambda x: x["pnl_pct"], reverse=True):
        wl = f"{s['wins']}W/{s['losses']}L"
        line = (
            f"{s['concept']:<22} {s['trades']:>6} {wl:<7} "
            f"{s['win_rate']:>5.1f}% {s['pnl_pct']:>+7.2f}% "
            f"{s['profit_factor']:>5.2f}x {s['avg_rr']:>5.2f} {s['max_dd']:>6.2f}% "
            f"{s['avg_mfe_r']:>5.2f} {s['avg_mae_r']:>5.2f} {s['avg_bars']:>5.1f}"
        )
        print(line)

    print("-" * 100)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Backtest individual PA concepts")
    p.add_argument("--concept", required=True,
                    help=f"Concept name or 'all'. Options: {', '.join(ALL_CONCEPTS)}")
    p.add_argument("--pair", default="BTC/USDT")
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--ltf", default="15m")
    p.add_argument("--mtf", default="1h")
    p.add_argument("--htf", default="4h")
    p.add_argument("--exchange", default="binance")
    p.add_argument("--balance", type=float, default=10000)
    p.add_argument("--risk-pct", type=float, default=1.0)
    p.add_argument("--fee-pct", type=float, default=0.0065)
    p.add_argument("--save-data", action="store_true")
    p.add_argument("--load-data", default=None)
    p.add_argument("--tp-data", default=None,
                    help="Optional sub-LTF CSV (e.g. 5m) for finer TP target detection")
    p.add_argument("--quiet", action="store_true")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    if args.quiet:
        logging.getLogger().setLevel(logging.WARNING)
        for name in ["core.signal_engine", "core.pa_engine", "core.market_structure",
                      "core.fvg_detector", "core.order_block", "core.liquidity", "strategies"]:
            logging.getLogger(name).setLevel(logging.WARNING)

    # 1. Data
    if args.load_data:
        print(f"Loading data from {args.load_data}...")
        from backtest.system_backtester import load_ohlcv_file
        ltf_df = load_ohlcv_file(args.load_data)
    else:
        ltf_df = fetch_ohlcv(args.pair, args.ltf, args.days, args.exchange)

    if args.save_data:
        out = f"data/{args.pair.replace('/', '_')}_{args.ltf}_{args.days}d.csv"
        Path("data").mkdir(exist_ok=True)
        ltf_df.to_csv(out)
        print(f"Data saved to {out}")

    # 2. Build MTF
    df_dict = build_mtf_from_ltf(ltf_df, ltf=args.ltf, mtf=args.mtf, htf=args.htf)

    # 2b. Optional sub-LTF for TP target detection (e.g. 5m)
    if args.tp_data:
        print(f"Loading TP sub-LTF data from {args.tp_data}...")
        from backtest.system_backtester import load_ohlcv_file
        sub_ltf_df = load_ohlcv_file(args.tp_data)
        # Infer timeframe from filename (e.g. "BTC_USDT_5m_90d.csv" → "5m")
        tp_tf = "5m"
        for candidate in ["1m", "3m", "5m", "10m"]:
            if candidate in str(args.tp_data):
                tp_tf = candidate
                break
        df_dict[tp_tf] = sub_ltf_df
        print(f"  {tp_tf}: {len(sub_ltf_df)} bars (sub-LTF for TP)")

    for tf, df in df_dict.items():
        print(f"  {tf}: {len(df)} bars")

    # 3. Config
    config = load_json_config(str(PROJECT_ROOT / "config" / "config.json"))
    risk_config = load_json_config(str(PROJECT_ROOT / "config" / "risk_config.json"))
    config["timeframes"] = {"htf": args.htf, "mtf": args.mtf, "ltf": args.ltf}
    config["market_type"] = "crypto"
    config["decision_mode"] = "pa_engine"
    config["current_pair"] = args.pair
    config["_backtest_mode"] = True  # skip risk gate for raw strategy performance

    # 4. Run
    concepts = ALL_CONCEPTS if args.concept == "all" else [args.concept]
    summaries = []
    for concept in concepts:
        summary = run_single_concept(concept, df_dict, config, risk_config, args)
        summaries.append(summary)

    # 5. Comparison (if multiple)
    if len(summaries) > 1:
        print_comparison_table(summaries)


if __name__ == "__main__":
    main()
