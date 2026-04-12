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
from backtest.pa_signal_generator import pa_signal_generator, make_concept_generator
from backtest.performance_report import generate_text_report, generate_plotly_report, export_trades_json
from core.utils import load_json_config


def fetch_ohlcv(
    pair: str,
    timeframe: str = "15m",
    days: int = 90,
    exchange_id: str = "binance",
    futures: bool = False,
) -> pd.DataFrame:
    """Fetch historical OHLCV data with pagination.

    Uses public API (no keys needed).
    If futures=True, appends :USDT to pair for perpetual swap markets.
    """
    exchange_class = getattr(ccxt, exchange_id)
    opts = {"enableRateLimit": True}
    if futures:
        opts["options"] = {"defaultType": "swap"}
    exchange = exchange_class(opts)

    fetch_pair = pair
    if futures and ":USDT" not in pair:
        fetch_pair = f"{pair}:USDT"

    tf_minutes = {
        "1m": 1, "5m": 5, "15m": 15, "30m": 30,
        "1h": 60, "4h": 240, "1d": 1440,
    }
    minutes = tf_minutes.get(timeframe, 15)
    candles_per_day = 1440 // minutes
    total_candles = candles_per_day * days
    # Bitget swap/futures API caps at 200 bars per request
    limit_per_call = 200 if (exchange_id == "bitget" and futures) else 1000

    since = exchange.milliseconds() - (days * 24 * 60 * 60 * 1000)
    all_data = []

    print(f"Fetching {total_candles} candles of {fetch_pair} {timeframe} ({days} days)...")

    while len(all_data) < total_candles:
        try:
            ohlcv = exchange.fetch_ohlcv(fetch_pair, timeframe, since=since, limit=limit_per_call)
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
    p.add_argument("--futures", action="store_true", help="Fetch from futures/swap market (appends :USDT)")
    p.add_argument("--balance", type=float, default=10000, help="Initial balance (default: 10000)")
    p.add_argument("--risk-pct", type=float, default=1.0, help="Risk per trade %% (default: 1.0)")
    p.add_argument("--fee-pct", type=float, default=0.0065, help="Fee per side %% (default: 0.0065)")
    p.add_argument("--save-data", action="store_true", help="Save fetched OHLCV to CSV")
    p.add_argument("--load-data", default=None, help="Load OHLCV from CSV instead of fetching")
    p.add_argument("--quiet", action="store_true", help="Suppress strategy logs")
    p.add_argument("--concept", default=None, help="Single concept to test (e.g. ob_retest)")
    p.add_argument("--all-concepts", action="store_true", help="Run each concept separately + combined")
    p.add_argument("--concepts", default=None, help="Comma-separated concepts (e.g. ob_retest,po3_amd,ftr_retest)")
    p.add_argument("--trail-only", action="store_true", help="After TP1, no TP2 -- just trail the remaining half")
    p.add_argument("--exit-tf", default=None, help="Finer TF for exit simulation (e.g. 5m). Fetches extra data.")
    p.add_argument("--debug-log", action="store_true", help="Save all BT_DBG + PA debug output to logs/bt_debug_<concept>_<pair>_<days>d.log")
    p.add_argument("--funding-rate", type=float, default=0.01, help="Funding rate per 8h in %% (default: 0.01)")
    p.add_argument("--walk-forward", action="store_true", help="Run walk-forward analysis (3 segments)")
    p.add_argument("--zone-dedup-hours", type=float, default=6.0, help="Zone dedup window in hours (default: 6h, 0 = disabled)")
    p.add_argument("--cooldown-hours", type=float, default=4.0, help="Post-SL cooldown in hours (default: 4, 0 = disabled)")
    p.add_argument("--tp1-cap", type=float, default=None, help="TP1 cap in R (default: 0.8R from config)")
    p.add_argument("--tp2-cap", type=float, default=None, help="TP2 cap in R (default: 2.5R from config)")
    p.add_argument("--btc-15m-path", default=None, help="Custom path to BTC 15m CSV (overrides auto-detection)")
    p.add_argument("--be-offset", type=float, default=0.0, help="BE offset in R after TP1 (default: 0.0 = exact entry, aligned with live)")
    p.add_argument("--tag", default=None, help="Custom tag for output filenames (e.g. v3_tp25)")
    p.add_argument("--btc-conflict-penalty", type=int, default=None,
                    help="BTC conflict penalty override (default: -3 from weights, use -999 for hard block)")
    p.add_argument("--fvg-entry-depth", type=float, default=None,
                    help="FVG entry depth (0.5=midpoint, 0.65=deeper, 0.75=distal). Default: 0.5")
    p.add_argument("--disp-entry-depth", type=float, default=None,
                    help="Displacement entry depth into body (0=open, 0.15=15%% deeper). Default: 0")
    p.add_argument("--ifvg-entry-depth", type=float, default=None,
                    help="IFVG entry depth (0=edge, 0.25=shallow, 0.5=CE, 0.75=deep). Default: 0.5")
    p.add_argument("--ifvg-entry-method", default=None, choices=["depth", "ob_entry", "fvg_c2_mid", "inv_high"],
                    help="IFVG entry method: depth=0.85 depth, ob_entry=inv candle open, fvg_c2_mid=FVG displacement candle midpoint, inv_high=inv candle high/low")
    p.add_argument("--confirm-bars", type=int, default=0,
                    help="Confirmation bars before entry (0=disabled, N=wait up to N 15m bars for directional close)")
    p.add_argument("--pd-reject", action="store_true",
                    help="Hard reject wrong P/D trades (short in discount, long in premium)")
    p.add_argument("--no-1h-zones", action="store_true",
                    help="Skip signals from 1h zones (aligned with live 1h→near-miss)")
    p.add_argument("--vsex-entry-method", default=None, choices=["tip", "fvg"],
                    help="vshape_extreme entry method: tip=V-shape edge (default), fvg=FVG in V-shape bounce leg")
    p.add_argument("--reanalysis", action="store_true",
                    help="Re-analyze at fill time (simulates live LimitWatcher)")
    return p.parse_args()


def run_single_backtest(
    ltf_df: pd.DataFrame,
    args: argparse.Namespace,
    config: dict,
    risk_config: dict,
    concept: str | None = None,
    exit_df: pd.DataFrame | None = None,
    base_tf: str | None = None,
) -> dict:
    """Run a single backtest, optionally filtered to one concept.

    Returns summary dict for comparison table.
    """
    df_dict = build_mtf_from_ltf(ltf_df, ltf=args.ltf, mtf=args.mtf, htf=args.htf, base_tf=base_tf)

    if concept:
        sig_gen = make_concept_generator(concept)
        label = f"PA ({concept})"
    else:
        sig_gen = pa_signal_generator
        label = "PA (all concepts)"

    trail_only = getattr(args, "trail_only", False)
    if trail_only:
        label += " [trail-only]"

    funding_rate = getattr(args, "funding_rate", 0.01)
    zone_dedup_h = getattr(args, "zone_dedup_hours", 6.0)
    cooldown_h = getattr(args, "cooldown_hours", 4.0)
    be_off = getattr(args, "be_offset", 0.0)
    confirm_bars = getattr(args, "confirm_bars", 0)
    reanalysis = config.get("_reanalysis", False)
    replay_cfg = SystemBacktestConfig(
        window_size=960,
        max_holding_candles=100,
        spread_bps=2.0,
        trail_only=trail_only,
        signal_check_every_n=1,  # check every bar for immediate SFP entry
        funding_rate_8h=funding_rate,
        zone_dedup_hours=zone_dedup_h,
        cooldown_hours=cooldown_h,
        be_offset_r=be_off,
        confirm_bars=confirm_bars,
        reanalysis_enabled=reanalysis,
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
        result_name=label,
        exit_df=exit_df,
    )

    # Print report
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")
    print(generate_text_report(result))

    suffix = concept or "all"
    tag_part = f"_{args.tag}" if args.tag else ""
    report_path = generate_plotly_report(
        result,
        output_html=f"logs/bt_{suffix}_{args.pair.replace('/', '_')}_{args.days}d{tag_part}.html",
    )
    if report_path:
        print(f"  Report: {report_path}")

    # Export detailed trade JSON for AI review
    json_path = export_trades_json(
        result,
        output_path=f"logs/bt_{suffix}_{args.pair.replace('/', '_')}_{args.days}d{tag_part}_trades.json",
    )
    print(f"  Trades JSON: {json_path}")

    # Summary for comparison table
    trades = result.trades or []
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    total_pnl = sum(t.pnl for t in trades)
    return {
        "concept": concept or "ALL",
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": f"{len(wins)/len(trades)*100:.1f}%" if trades else "N/A",
        "pnl": total_pnl,
        "pnl_pct": f"{total_pnl/args.balance*100:+.2f}%",
        "final_bal": args.balance + total_pnl,
    }


def print_comparison_table(summaries: list[dict], balance: float) -> None:
    """Print a side-by-side comparison of all concept backtests."""
    print(f"\n{'='*80}")
    print(f"  COMPARISON TABLE — {len(summaries)} backtests")
    print(f"{'='*80}")
    header = f"{'Concept':<22} {'Trades':>6} {'Win':>4} {'Loss':>4} {'WR':>7} {'PnL':>10} {'PnL%':>8} {'Final':>10}"
    print(header)
    print("-" * 80)
    for s in summaries:
        line = (
            f"{s['concept']:<22} {s['trades']:>6} {s['wins']:>4} {s['losses']:>4} "
            f"{s['win_rate']:>7} {s['pnl']:>10.2f} {s['pnl_pct']:>8} {s['final_bal']:>10.2f}"
        )
        print(line)
    print("-" * 80)


def run_walk_forward(
    ltf_df: pd.DataFrame,
    args: argparse.Namespace,
    config: dict,
    risk_config: dict,
    concept: str | None = None,
    exit_df: pd.DataFrame | None = None,
    n_segments: int = 3,
) -> None:
    """Run walk-forward analysis by splitting data into segments."""
    window_size = 220  # must match replay_cfg
    total_bars = len(ltf_df)
    usable_bars = total_bars - window_size
    if usable_bars < n_segments * 100:
        print(f"  Not enough data for {n_segments}-segment walk-forward ({usable_bars} usable bars)")
        return

    segment_size = usable_bars // n_segments
    summaries = []

    for seg in range(n_segments):
        seg_start = seg * segment_size
        seg_end = (seg + 1) * segment_size + window_size if seg < n_segments - 1 else total_bars
        seg_df = ltf_df.iloc[seg_start:seg_end].copy()

        seg_start_date = seg_df.index[window_size].strftime("%Y-%m-%d")
        seg_end_date = seg_df.index[-1].strftime("%Y-%m-%d")
        print(f"\n{'='*60}")
        print(f"  WALK-FORWARD Segment {seg+1}/{n_segments}: {seg_start_date} → {seg_end_date} ({len(seg_df)} bars)")
        print(f"{'='*60}")

        # Build segment exit_df if available
        seg_exit_df = None
        if exit_df is not None:
            seg_exit_mask = (exit_df.index >= seg_df.index[0]) & (exit_df.index <= seg_df.index[-1])
            seg_exit_df = exit_df.loc[seg_exit_mask]

        s = run_single_backtest(seg_df, args, config, risk_config, concept=concept, exit_df=seg_exit_df)
        s["segment"] = f"Seg{seg+1} ({seg_start_date})"
        s["concept"] = s["segment"]
        summaries.append(s)

    # Print walk-forward comparison
    print(f"\n{'='*80}")
    print(f"  WALK-FORWARD COMPARISON — {n_segments} segments")
    print(f"{'='*80}")
    header = f"{'Segment':<30} {'Trades':>6} {'Win':>4} {'Loss':>4} {'WR':>7} {'PnL':>10} {'PnL%':>8}"
    print(header)
    print("-" * 80)
    pnl_values = []
    for s in summaries:
        line = (
            f"{s['segment']:<30} {s['trades']:>6} {s['wins']:>4} {s['losses']:>4} "
            f"{s['win_rate']:>7} {s['pnl']:>10.2f} {s['pnl_pct']:>8}"
        )
        print(line)
        pnl_values.append(s["pnl"])
    print("-" * 80)

    # Consistency check
    if len(pnl_values) >= 2 and max(abs(p) for p in pnl_values) > 0:
        avg_pnl = sum(pnl_values) / len(pnl_values)
        max_dev = max(abs(p - avg_pnl) for p in pnl_values)
        consistency = "CONSISTENT" if avg_pnl != 0 and max_dev / abs(avg_pnl) < 0.5 else "INCONSISTENT"
        profitable_segs = sum(1 for p in pnl_values if p > 0)
        print(f"  Profitable segments: {profitable_segs}/{len(pnl_values)}")
        print(f"  Avg PnL: {avg_pnl:.2f}  Max deviation: {max_dev:.2f}  → {consistency}")
    print("=" * 80)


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

    # --debug-log: tee all print + PA debug output to file
    _debug_log_file = None
    if getattr(args, "debug_log", False):
        concept_tag = args.concepts or args.concept or "all"
        if concept_tag and "," in str(concept_tag):
            concept_tag = concept_tag.replace(",", "+")
        pair_tag = args.pair.replace("/", "_")
        log_path = f"logs/bt_debug_{concept_tag}_{pair_tag}_{args.days}d.log"
        Path("logs").mkdir(exist_ok=True)
        _debug_log_file = open(log_path, "w", encoding="utf-8")

        # Redirect print to both stdout and file
        import builtins
        _orig_print = builtins.print
        def _tee_print(*a, **kw):
            _orig_print(*a, **kw)
            kw_file = {k: v for k, v in kw.items() if k not in ("file", "flush")}
            _orig_print(*a, file=_debug_log_file, flush=True, **kw_file)
        builtins.print = _tee_print

        # Also capture PA engine / signal_validator debug logs to file
        file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(logging.Formatter("%(name)s: %(message)s"))
        for name in [
            "core.pa_engine", "core.signal_validator",
            "backtest.system_backtester", "backtest.backtester",
        ]:
            lg = logging.getLogger(name)
            lg.addHandler(file_handler)
            lg.setLevel(logging.DEBUG)

        _orig_print(f"  Debug log: {log_path}")

    # 1. Get data
    # Detect if loaded data is finer than LTF (e.g. 5m data for 15m LTF)
    _base_tf = None
    if args.load_data:
        print(f"Loading data from {args.load_data}...")
        from backtest.system_backtester import load_ohlcv_file
        ltf_df = load_ohlcv_file(args.load_data)
        # Auto-detect base TF from filename (e.g. BTC_USDT_5m_120d.csv)
        import re
        _tf_match = re.search(r"_(\d+[mhd])_", args.load_data)
        if _tf_match:
            file_tf = _tf_match.group(1)
            if file_tf != args.ltf:
                _base_tf = file_tf
                print(f"  Base TF detected: {_base_tf} → will build {args.ltf}/{args.mtf}/{args.htf} from it")
        # Trim to last N days if --days is shorter than loaded data
        if ltf_df.index.tz is None:
            ltf_df.index = ltf_df.index.tz_localize("UTC")
        data_days = (ltf_df.index[-1] - ltf_df.index[0]).days
        if args.days < data_days:
            cutoff = ltf_df.index[-1] - pd.Timedelta(days=args.days)
            ltf_df = ltf_df[ltf_df.index >= cutoff]
            print(f"  Trimmed to last {args.days}d: {len(ltf_df)} bars ({ltf_df.index[0]} → {ltf_df.index[-1]})")
    else:
        ltf_df = fetch_ohlcv(
            pair=args.pair,
            timeframe=args.ltf,
            days=args.days,
            exchange_id=args.exchange,
            futures=args.futures,
        )

    if args.save_data:
        out_path = f"data/{args.pair.replace('/', '_')}_{args.ltf}_{args.days}d.csv"
        Path("data").mkdir(exist_ok=True)
        ltf_df.to_csv(out_path)
        print(f"Data saved to {out_path}")

    # 2. Config
    config_path = PROJECT_ROOT / "config" / "config.json"
    risk_config_path = PROJECT_ROOT / "config" / "risk_config.json"
    config = load_json_config(str(config_path))
    risk_config = load_json_config(str(risk_config_path))
    config["timeframes"] = {"htf": args.htf, "mtf": args.mtf, "ltf": args.ltf}
    config["market_type"] = "crypto"
    config["decision_mode"] = "pa_engine"
    config["_backtest_mode"] = True  # skip risk gate for raw strategy measurement

    # TP cap overrides (for A/B testing)
    if args.tp1_cap is not None:
        config["tp1_cap_r"] = args.tp1_cap
        print(f"  TP1 cap override: {args.tp1_cap}R")
    if args.tp2_cap is not None:
        config["tp2_cap_r"] = args.tp2_cap
        print(f"  TP2 cap override: {args.tp2_cap}R")

    # BTC conflict penalty override (for A/B testing)
    if args.btc_conflict_penalty is not None:
        config["_btc_conflict_penalty"] = args.btc_conflict_penalty
        label = "BLOCK" if args.btc_conflict_penalty == -999 else str(args.btc_conflict_penalty)
        print(f"  BTC conflict penalty override: {label}")

    # Entry depth overrides
    if args.fvg_entry_depth is not None:
        config["_fvg_entry_depth"] = args.fvg_entry_depth
        print(f"  FVG entry depth: {args.fvg_entry_depth} (0.5=CE, 0.65=deep, 0.75=distal)")
    if args.disp_entry_depth is not None:
        config["_disp_entry_depth"] = args.disp_entry_depth
        print(f"  Displacement entry depth: {args.disp_entry_depth}")
    if args.ifvg_entry_depth is not None:
        config["_ifvg_entry_depth"] = args.ifvg_entry_depth
        print(f"  IFVG entry depth: {args.ifvg_entry_depth} (0=edge, 0.25=shallow, 0.5=CE, 0.75=deep)")
    if args.ifvg_entry_method is not None:
        config["_ifvg_entry_method"] = args.ifvg_entry_method
        print(f"  IFVG entry method: {args.ifvg_entry_method}")
    if getattr(args, "pd_reject", False):
        config["_pd_reject"] = True
        print("  P/D Hard Reject: ON (short in discount, long in premium = REJECT)")
    if getattr(args, "no_1h_zones", False):
        config["_no_1h_zones"] = True
        print("  No 1H Zones: ON (skip signals from 1h zones, aligned with live)")
    if getattr(args, "vsex_entry_method", None) is not None:
        config["_vshape_entry_method"] = args.vsex_entry_method
        print(f"  VSEX entry method: {args.vsex_entry_method} (tip=V-edge, fvg=bounce-leg FVG)")
    if getattr(args, "reanalysis", False):
        config["_reanalysis"] = True
        print("  Re-analysis: ON (LimitWatcher simulation at fill time)")

    # BTC 4H for altcoin correlation filter (parity with live scan_pair)
    # Live builds BTC 4H from 15m via resample_ohlcv — do the same here.
    pair_norm = args.pair.replace("/", "").upper()
    if pair_norm not in ("BTCUSDT", "BTCUSD"):
        from backtest.system_backtester import resample_ohlcv, load_ohlcv_file as _load_ohlcv
        btc_15m_csv = args.btc_15m_path or f"data/BTC_USDT_15m_{args.days}d.csv"

        # --save-data: fetch fresh BTC 15m alongside altcoin (same time window)
        if args.save_data:
            print("Fetching fresh BTC/USDT 15m data (same time window as altcoin)...")
            btc_15m = fetch_ohlcv("BTC/USDT", "15m", days=args.days, futures=args.futures)
            if btc_15m.index.tz is None:
                btc_15m.index = btc_15m.index.tz_localize("UTC")
            btc_15m.to_csv(btc_15m_csv)
            print(f"  BTC 15m saved to {btc_15m_csv} ({len(btc_15m)} bars)")
            btc_4h_df = resample_ohlcv(btc_15m, "4h")
        else:
            # Fallback: try larger CSV if exact days doesn't exist (e.g. 60d → 120d)
            if not Path(btc_15m_csv).exists():
                for fallback_days in [120, 90, 180]:
                    fallback_csv = f"data/BTC_USDT_15m_{fallback_days}d.csv"
                    if Path(fallback_csv).exists():
                        btc_15m_csv = fallback_csv
                        break
            if Path(btc_15m_csv).exists():
                print(f"Loading BTC 15m from {btc_15m_csv} → building 4H (same as live)...")
                btc_15m = _load_ohlcv(btc_15m_csv)
                if btc_15m.index.tz is None:
                    btc_15m.index = btc_15m.index.tz_localize("UTC")
                btc_4h_df = resample_ohlcv(btc_15m, "4h")
            else:
                print("BTC 15m CSV not found, fetching BTC/USDT 4h from exchange...")
                btc_4h_df = fetch_ohlcv("BTC/USDT", "4h", days=args.days + 30, futures=args.futures)
        config["_btc_4h_df"] = btc_4h_df
        print(f"  BTC 4h: {len(btc_4h_df)} bars")

    trail_label = " | trail-only" if args.trail_only else ""
    exit_label = f" | exit-tf: {args.exit_tf}" if args.exit_tf else ""
    print(f"\n  Pair: {args.pair} | Days: {args.days} | TFs: {args.htf}/{args.mtf}/{args.ltf}{trail_label}{exit_label}")
    confirm_label = f" | confirm: {args.confirm_bars}bar" if args.confirm_bars > 0 else ""
    print(f"  Balance: {args.balance} | Risk: {args.risk_pct}% | Fee: {args.fee_pct}%{confirm_label}")

    # Fetch finer-grained data for exit simulation if requested
    exit_df = None
    if args.exit_tf:
        exit_csv = f"data/{args.pair.replace('/', '_')}_{args.exit_tf}_{args.days}d.csv"
        if args.save_data:
            # --save-data: always fetch fresh exit data too
            print(f"Fetching fresh {args.exit_tf} data for exit simulation...")
            exit_df = fetch_ohlcv(
                pair=args.pair,
                timeframe=args.exit_tf,
                days=args.days,
                exchange_id=args.exchange,
                futures=args.futures,
            )
            Path("data").mkdir(exist_ok=True)
            exit_df.to_csv(exit_csv)
            print(f"  Exit data saved to {exit_csv}")
        elif Path(exit_csv).exists():
            print(f"Loading exit data from {exit_csv}...")
            from backtest.system_backtester import load_ohlcv_file
            exit_df = load_ohlcv_file(exit_csv)
        else:
            # Fallback: try larger CSV
            for fallback_days in [120, 90, 180]:
                fallback_exit = f"data/{args.pair.replace('/', '_')}_{args.exit_tf}_{fallback_days}d.csv"
                if Path(fallback_exit).exists():
                    exit_csv = fallback_exit
                    break
            if Path(exit_csv).exists():
                print(f"Loading exit data from {exit_csv}...")
                from backtest.system_backtester import load_ohlcv_file
                exit_df = load_ohlcv_file(exit_csv)
            else:
                print(f"Fetching {args.exit_tf} data for exit simulation...")
                exit_df = fetch_ohlcv(
                    pair=args.pair,
                    timeframe=args.exit_tf,
                    days=args.days,
                    exchange_id=args.exchange,
                    futures=args.futures,
                )
                Path("data").mkdir(exist_ok=True)
                exit_df.to_csv(exit_csv)
                print(f"  Exit data saved to {exit_csv}")
        # Trim exit_df to match ltf_df date range
        if exit_df.index.tz is None:
            exit_df.index = exit_df.index.tz_localize("UTC")
        exit_df = exit_df[(exit_df.index >= ltf_df.index[0]) & (exit_df.index <= ltf_df.index[-1] + pd.Timedelta(hours=1))]
        print(f"  Exit bars: {len(exit_df)} ({args.exit_tf})")

    # 3. Run backtest(s)
    ALL_CONCEPTS = ["ob_retest", "fvg_retrace", "displacement_ob", "fvg_poi_anchored", "poi_edge", "liq_sweep_cisd"]

    try:
        # --walk-forward: split data into segments and compare
        if getattr(args, "walk_forward", False):
            wf_concept = args.concept or (args.concepts if args.concepts and "," not in args.concepts else None)
            run_walk_forward(ltf_df, args, config, risk_config, concept=wf_concept, exit_df=exit_df)

        # --concepts flag: comma-separated list to use as combined active set
        elif args.concepts:
            concept_list = [c.strip() for c in args.concepts.split(",")]
            print(f"  Active concepts: {concept_list}")
            sig_gen = make_concept_generator(concept_list)
            label = f"PA ({'+'.join(concept_list)})"
            trail_only = getattr(args, "trail_only", False)
            if trail_only:
                label += " [trail-only]"
            funding_rate = getattr(args, "funding_rate", 0.01)
            zone_dedup_h = getattr(args, "zone_dedup_hours", 6.0)
            cooldown_h = getattr(args, "cooldown_hours", 4.0)
            be_off = getattr(args, "be_offset", 0.0)
            confirm_bars = getattr(args, "confirm_bars", 0)
            reanalysis = config.get("_reanalysis", False)
            replay_cfg = SystemBacktestConfig(window_size=960, max_holding_candles=100, spread_bps=2.0, trail_only=trail_only, signal_check_every_n=1, funding_rate_8h=funding_rate, zone_dedup_hours=zone_dedup_h, cooldown_hours=cooldown_h, be_offset_r=be_off, confirm_bars=confirm_bars, reanalysis_enabled=reanalysis)
            bt = SystemBacktester(slippage_pct=0.05, fee_pct=args.fee_pct, initial_balance=args.balance,
                                  risk_per_trade_pct=args.risk_pct, replay_config=replay_cfg, signal_generator=sig_gen)
            df_dict = build_mtf_from_ltf(ltf_df, ltf=args.ltf, mtf=args.mtf, htf=args.htf, base_tf=_base_tf)
            result = bt.run(df_dict=df_dict, config=config, risk_config=risk_config,
                            ai_config={"enabled": False}, pair=args.pair, result_name=label, exit_df=exit_df)
            print(f"\n{'='*60}\n  {label}\n{'='*60}")
            print(generate_text_report(result))
            tag_part = f"_{args.tag}" if args.tag else ""
            rp = generate_plotly_report(result, output_html=f"logs/bt_custom_{args.pair.replace('/', '_')}_{args.days}d{tag_part}.html")
            if rp:
                print(f"  Report: {rp}")
            jp = export_trades_json(result, output_path=f"logs/bt_custom_{args.pair.replace('/', '_')}_{args.days}d{tag_part}_trades.json")
            print(f"  Trades JSON: {jp}")

        elif args.all_concepts:
            summaries = []
            for c in ALL_CONCEPTS:
                s = run_single_backtest(ltf_df, args, config, risk_config, concept=c, exit_df=exit_df, base_tf=_base_tf)
                summaries.append(s)
            s = run_single_backtest(ltf_df, args, config, risk_config, concept=None, exit_df=exit_df, base_tf=_base_tf)
            summaries.append(s)
            print_comparison_table(summaries, args.balance)

        elif args.concept:
            run_single_backtest(ltf_df, args, config, risk_config, concept=args.concept, exit_df=exit_df, base_tf=_base_tf)

        else:
            run_single_backtest(ltf_df, args, config, risk_config, concept=None, exit_df=exit_df, base_tf=_base_tf)

    finally:
        # Close debug log file
        if _debug_log_file is not None:
            import builtins
            builtins.print = _orig_print  # noqa: F821
            _debug_log_file.close()
            print(f"  Debug log saved: {log_path}")


if __name__ == "__main__":
    main()
