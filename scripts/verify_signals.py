import asyncio
import os
import json
from datetime import datetime, timezone
import pandas as pd
import asyncpg

# Path handling
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from exchange.ccxt_exchange import CCXTExchange
from exchange.twelvedata_exchange import TwelveDataExchange

async def run_verification():
    try:
        with open("config/.db_url") as f:
            url_line = f.read().strip()
            if "=" in url_line:
                url = url_line.split("=", 1)[1].strip()
            else:
                url = url_line
    except Exception as e:
        print("Error reading db_url:", e)
        return

    conn = await asyncpg.connect(url)
    
    with open("config/exchanges.json", "r") as f:
        keys = json.load(f)
        
    crypto_ex = CCXTExchange("bitget")
    forex_ex = TwelveDataExchange(keys.get("twelvedata", {}))
    
    signals = await conn.fetch("SELECT * FROM tracked_signals WHERE status = 'active' ORDER BY signal_time DESC")
    print(f"Verifying {len(signals)} ACTIVE signals by playing back 5m candles...")
    
    anomalies = 0
    
    for sig in signals:
        pair = sig["pair"]
        direction = sig["direction"]
        entry = float(sig["entry_price"])
        sl = float(sig["stop_loss"])
        tps = json.loads(sig["take_profit"]) if isinstance(sig["take_profit"], str) else (sig["take_profit"] or [])
        sig_time = sig["signal_time"]
        if sig_time.tzinfo is None:
            sig_time = sig_time.replace(tzinfo=timezone.utc)
            
        is_forex = "/" not in pair
        ex = forex_ex if is_forex else crypto_ex
        
        try:
            time_since = (datetime.now(timezone.utc) - sig_time).total_seconds()
            candles_needed = int(time_since / 300) + 10 # 5m candles
            limit = min(1000, max(100, candles_needed))
            
            df = await ex.get_ohlcv(pair, "5m", limit=limit)
            if df is None or df.empty:
                continue
                
            if hasattr(df.index, "tz") and df.index.tz is None:
                df.index = df.index.tz_localize("UTC")
                
            recent = df[df.index >= sig_time]
            if recent.empty:
                continue
                
            tp_hit = 0
            sl_hit = False
            be_hit = False
            
            for index, row in recent.iterrows():
                h = float(row["high"])
                l = float(row["low"])
                
                if direction == "long":
                    if tp_hit > 0:
                        if l <= entry:
                            be_hit = True
                            break
                    elif l <= sl:
                        sl_hit = True
                        break
                        
                    if tp_hit < len(tps) and h >= tps[tp_hit]:
                        tp_hit += 1
                else: # short
                    if tp_hit > 0:
                        if h >= entry:
                            be_hit = True
                            break
                    elif h >= sl:
                        sl_hit = True
                        break
                        
                    if tp_hit < len(tps) and l <= tps[tp_hit]:
                        tp_hit += 1
                        
            # Analyze divergence
            if sl_hit or tp_hit > 0 or be_hit:
                anomalies += 1
                print(f"\n[ANOMALY] {pair} ({direction}):")
                print(f" - Signal Time : {sig_time}")
                print(f" - Entry: {entry}, SL: {sl}, TP1: {tps[0]}")
                print(f" - DB Status   : {sig['status']} (Should NOT be active!)")
                if sl_hit: print(" - SIMULATION  : SL HIT")
                elif be_hit: print(" - SIMULATION  : BREAKEVEN (TP1 hit then returned to entry)")
                elif tp_hit > 0: print(f" - SIMULATION  : TP{tp_hit} HIT")
                
        except Exception as e:
            pass

    print(f"\nDone. Found {anomalies} anomalies where a signal is ACTIVE but actually hit something.")
    await conn.close()

if __name__ == "__main__":
    asyncio.run(run_verification())
