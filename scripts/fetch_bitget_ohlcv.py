#!/usr/bin/env python3
"""Fetch public OHLCV from Bitget via ccxt and save CSV/Parquet."""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


TF_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch Bitget OHLCV and save to CSV/Parquet")
    p.add_argument("--symbol", default="BTC/USDT", help="CCXT symbol (default: BTC/USDT)")
    p.add_argument("--timeframe", default="15m", help="OHLCV timeframe (default: 15m)")
    p.add_argument("--days", type=int, default=90, help="Days of history to fetch (default: 90)")
    p.add_argument("--limit", type=int, default=200, help="Per-request candle limit (default: 200)")
    p.add_argument("--out", default=None, help="Output path (.csv or .parquet)")
    p.add_argument("--sleep-ms", type=int, default=250, help="Sleep between requests")
    return p.parse_args()


def _default_output(symbol: str, timeframe: str, days: int) -> Path:
    safe = symbol.replace("/", "").replace(":", "_").lower()
    return PROJECT_ROOT / "data" / f"{safe}_{timeframe}_{days}d.csv"


def main() -> None:
    args = _parse_args()

    if args.timeframe not in TF_MS:
        raise SystemExit(f"Unsupported timeframe: {args.timeframe}")

    try:
        import ccxt
    except ImportError as e:
        raise SystemExit("ccxt not installed in current environment") from e

    out_path = Path(args.out) if args.out else _default_output(args.symbol, args.timeframe, args.days)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ex = ccxt.bitget({
        "enableRateLimit": True,
        "options": {"defaultType": "swap"},
    })

    now_ms = ex.milliseconds()
    tf_ms = TF_MS[args.timeframe]
    since_ms = now_ms - (args.days * 24 * 60 * 60 * 1000)
    all_rows: list[list] = []
    cursor = since_ms
    # Bitget often hard-caps OHLCV batch size to ~200 even if a higher limit is requested.
    per_req_est = min(max(args.limit, 1), 200)
    max_loops = math.ceil((args.days * 24 * 60 * 60 * 1000) / (per_req_est * tf_ms)) + 20

    print(f"[fetch] exchange=bitget symbol={args.symbol} tf={args.timeframe} days={args.days}")
    print(f"[fetch] since={pd.to_datetime(since_ms, unit='ms', utc=True)} now={pd.to_datetime(now_ms, unit='ms', utc=True)}")

    loops = 0
    try:
        while cursor < now_ms and loops < max_loops:
            loops += 1
            batch = ex.fetch_ohlcv(args.symbol, timeframe=args.timeframe, since=cursor, limit=args.limit)
            if not batch:
                break

            all_rows.extend(batch)
            last_ts = int(batch[-1][0])
            next_cursor = last_ts + tf_ms
            print(f"[fetch] loop={loops} got={len(batch)} last={pd.to_datetime(last_ts, unit='ms', utc=True)}")

            if next_cursor <= cursor:
                break
            cursor = next_cursor

            time.sleep(max(args.sleep_ms, 0) / 1000.0)
    finally:
        try:
            ex.close()
        except Exception:
            pass

    if not all_rows:
        raise SystemExit("No OHLCV rows fetched.")

    df = pd.DataFrame(all_rows, columns=["timestamp_ms", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates(subset=["timestamp_ms"]).sort_values("timestamp_ms")
    df["timestamp"] = pd.to_datetime(df["timestamp_ms"], unit="ms", utc=True)
    df = df[["timestamp", "open", "high", "low", "close", "volume"]]

    # Trim to requested since boundary after dedupe
    df = df[df["timestamp"] >= pd.to_datetime(since_ms, unit="ms", utc=True)]

    if str(out_path).lower().endswith(".parquet"):
        df.to_parquet(out_path, index=False)
    else:
        df.to_csv(out_path, index=False)

    print(f"[saved] rows={len(df)} path={out_path}")
    print(df.head(3).to_string(index=False))
    print(df.tail(3).to_string(index=False))


if __name__ == "__main__":
    main()
