#!/usr/bin/env python3
"""Download 1m OHLCV data and resample to needed timeframes."""

from __future__ import annotations
import sys
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_pa_backtest import fetch_ohlcv
from backtest.system_backtester import resample_ohlcv, load_ohlcv_file


def main():
    p = argparse.ArgumentParser(description="Download 1m data and resample")
    p.add_argument("--pairs", required=True, help="Comma-separated pairs (e.g. BTC/USDT,ETH/USDT)")
    p.add_argument("--days", type=int, default=365, help="Days of history")
    p.add_argument("--btc-15m", action="store_true", help="Also create BTC 15m CSV (for altcoin btc_trend)")
    p.add_argument("--force", action="store_true", help="Re-download even if file exists")
    p.add_argument("--exchange", default="binance", help="Exchange for data (default: binance)")
    args = p.parse_args()

    pairs = [p.strip() for p in args.pairs.split(",")]
    data_dir = PROJECT_ROOT / "data"
    data_dir.mkdir(exist_ok=True)

    for pair in pairs:
        tag = pair.replace("/", "_")
        out_path = data_dir / f"{tag}_1m_{args.days}d.csv"

        if out_path.exists() and not args.force:
            print(f"\n[SKIP] {out_path} already exists ({out_path.stat().st_size / 1e6:.1f} MB)")
            continue
        if out_path.exists() and args.force:
            out_path.unlink()
            print(f"[FORCE] Deleted old {out_path.name}")

        print(f"\n{'='*50}")
        print(f"Downloading {pair} 1m {args.days}d...")
        print(f"{'='*50}")
        df = fetch_ohlcv(pair, "1m", args.days, futures=True, exchange_id=args.exchange)
        df.to_csv(out_path)
        print(f"Saved: {out_path} ({len(df)} bars)")

    # BTC 15m resample for altcoin btc_trend
    if args.btc_15m:
        btc_1m_path = data_dir / f"BTC_USDT_1m_{args.days}d.csv"
        btc_15m_path = data_dir / f"BTC_USDT_15m_{args.days}d.csv"
        if btc_1m_path.exists():
            print(f"\nResampling BTC 1m → 15m...")
            btc_1m = load_ohlcv_file(str(btc_1m_path))
            if btc_1m.index.tz is None:
                import pandas as pd
                btc_1m.index = btc_1m.index.tz_localize("UTC")
            btc_15m = resample_ohlcv(btc_1m, "15m")
            btc_15m.to_csv(btc_15m_path)
            print(f"Saved: {btc_15m_path} ({len(btc_15m)} bars)")
        else:
            print(f"\nWARNING: {btc_1m_path} not found, cannot resample BTC 15m")

    print(f"\n{'='*50}")
    print("DONE")
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
