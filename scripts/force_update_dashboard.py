import asyncio
import asyncio
import asyncpg
import json
import aiohttp
import os
from pathlib import Path

root_dir = Path(__file__).resolve().parent.parent

async def get_klines(session, symbol):
    # Format symbol for Bitget (BNB/USDT -> BNBUSDT)
    fmt_symbol = symbol.replace("/", "")
    url = f"https://api.bitget.com/api/v2/spot/public/candles?symbol={fmt_symbol}&granularity=15min&limit=100"
    try:
        async with session.get(url, timeout=10) as resp:
            if resp.status == 200:
                data = await resp.json()
                # Bitget returns the klines inside the 'data' key
                return data.get("data", [])
    except Exception as e:
        print(f"Fetch failed for {fmt_symbol}: {e}")
    return None

async def main():
    try:
        with open(os.path.join(root_dir, "config", ".db_url")) as f:
            url_line = f.read().strip()
            url = url_line.split("=", 1)[1].strip() if "=" in url_line else url_line
    except Exception as e:
        print("Error reading db_url:", e)
        return

    db = await asyncpg.connect(url)
    signals = await db.fetch("SELECT * FROM tracked_signals WHERE status = 'active'")
    print(f"Checking {len(signals)} ACTIVE signals on dashboard using Binance Public API...")
    
    updated = 0
    async with aiohttp.ClientSession() as session:
        for sig in signals:
            pair = sig["pair"]
            direction = sig["direction"]
            entry = float(sig["entry_price"])
            sl = float(sig["stop_loss"])
            tps = json.loads(sig["take_profit"]) if isinstance(sig["take_profit"], str) else (sig["take_profit"] or [])
            
            try:
                if "/" not in pair: continue # Skip forex for now
                
                klines = await get_klines(session, pair)
                if not klines: continue
                    
                # Bitget klines format: [timestamp, open, high, low, close, base_vol, quote_vol]
                # High is index 2, Low is index 3
                highs = [float(k[2]) for k in klines]
                lows = [float(k[3]) for k in klines]
                max_h = max(highs)
                min_l = min(lows)
                
                new_status = None
                if direction == "long":
                    if min_l <= sl:
                        new_status = "sl_hit"
                    elif tps and max_h >= tps[0]:
                        new_status = "tp1_hit"
                else:
                    if max_h >= sl:
                        new_status = "sl_hit"
                    elif tps and min_l <= tps[0]:
                        new_status = "tp1_hit"
                        
                if new_status:
                    await db.execute("UPDATE tracked_signals SET status = $1 WHERE id = $2", new_status, sig["id"])
                    print(f"[{pair}] UPDATED: {new_status.upper()}")
                    updated += 1
                    
            except Exception as e:
                print(f"Could not check {pair}: {e}")
                
    await db.close()
    print(f"Done! {updated} signals were updated on the dashboard.")

if __name__ == "__main__":
    asyncio.run(main())
