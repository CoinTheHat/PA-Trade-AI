"""Fetch 1m OHLCV data (60d) from Binance, resample to 15m. All tokens."""
import sys, time
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import ccxt
import pandas as pd

binance_pairs = [
    "BTC/USDT", "ETH/USDT", "SOL/USDT", "PEPE/USDT",
    "UNI/USDT", "OP/USDT", "LTC/USDT",
]
bybit_pairs = [
    "HYPE/USDT",  # not listed on Binance
]
days = 60


def fetch_pair(exchange, pair, days):
    """Fetch 1m data, resample to 15m, save both."""
    print(f"\n{'='*60}")
    print(f"Fetching {pair} 1m {days}d from {exchange.id}...")

    candles_per_day = 1440
    total_candles = candles_per_day * days
    since = exchange.milliseconds() - (days * 24 * 60 * 60 * 1000)
    all_data = []
    prev_len = 0

    while len(all_data) < total_candles:
        try:
            ohlcv = exchange.fetch_ohlcv(pair, "1m", since=since, limit=1000)
        except Exception as e:
            print(f"  Error: {e}, retrying...")
            time.sleep(5)
            continue
        if not ohlcv:
            break
        all_data.extend(ohlcv)
        since = ohlcv[-1][0] + 1
        pct = min(100, len(all_data) / total_candles * 100)
        print(f"  {len(all_data)}/{total_candles} ({pct:.0f}%)", end="\r")
        if len(all_data) == prev_len:
            break
        if len(ohlcv) < 50:
            break
        prev_len = len(all_data)
        time.sleep(exchange.rateLimit / 1000)

    df_1m = pd.DataFrame(all_data, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df_1m["timestamp"] = pd.to_datetime(df_1m["timestamp"], unit="ms", utc=True)
    df_1m = df_1m.set_index("timestamp")
    df_1m = df_1m[~df_1m.index.duplicated(keep="first")]
    df_1m = df_1m.sort_index()

    sym = pair.replace("/", "_")
    fname_1m = f"data/{sym}_1m_{days}d.csv"
    df_1m.to_csv(fname_1m)
    print(f"\n  Saved: {fname_1m} ({len(df_1m)} candles, {df_1m.index[0]} to {df_1m.index[-1]})")

    df_15m = df_1m.resample("15min").agg({
        "open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"
    }).dropna()
    fname_15m = f"data/{sym}_15m_{days}d.csv"
    df_15m.to_csv(fname_15m)
    print(f"  Saved: {fname_15m} ({len(df_15m)} candles, {df_15m.index[0]} to {df_15m.index[-1]})")


# --- Binance pairs ---
binance = ccxt.binance({"enableRateLimit": True})
for pair in binance_pairs:
    fetch_pair(binance, pair, days)

# --- Bybit pairs ---
bybit = ccxt.bybit({"enableRateLimit": True})
for pair in bybit_pairs:
    fetch_pair(bybit, pair, days)

print("\nAll done! Files ready for backtest.")
