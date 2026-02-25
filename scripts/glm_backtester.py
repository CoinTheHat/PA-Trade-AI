import os
import sys
import json
import asyncio
import argparse
import pandas as pd
import csv
import pandas_ta as ta
import ccxt.async_support as ccxt
from datetime import datetime, timedelta, timezone
from google import genai
from google.genai import types
from rich.console import Console

# Add parent directory to path so we can import core modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.fvg_detector import get_active_fvgs, detect_fvg
from core.order_block import get_active_obs, detect_order_blocks
from core.sr_channels import get_sr_channels
from ai.market_commentator import AI_ANALYSIS_TEMPLATE

console = Console()

# --- Config ---
SYMBOL = "BTC/USDT"
TIMEFRAME = "15m"
DAYS = 180
CSV_FILE = f"data/{SYMBOL.replace('/', '')}_{TIMEFRAME}_{DAYS}d.csv"

# Initialize Gemini Client
import os
import sys
import json
with open('config/config.json', 'r') as f:
    config = json.load(f)
    GEMINI_API_KEY = config.get('gemini_api_key') or os.environ.get('GEMINI_API_KEY')
    
if not GEMINI_API_KEY:
    console.print("[yellow]Using injected Gemini API Key...[/yellow]")
    GEMINI_API_KEY = "AIzaSyDMJ_wBKaWzbXrT5Tdcgnlj4muWqb0tQEE"

client = genai.Client(api_key=GEMINI_API_KEY)


async def fetch_historical_data() -> pd.DataFrame:
    if os.path.exists(CSV_FILE):
        console.print(f"[green]Loading cached data from {CSV_FILE}...[/green]")
        df = pd.read_csv(CSV_FILE, index_col=0, parse_dates=True)
        return df

    console.print(f"[yellow]Fetching {DAYS} days of {TIMEFRAME} data for {SYMBOL} directly from Bybit REST...[/yellow]")
    import requests
    
    end_time = datetime.now(timezone.utc)
    start_time = end_time - timedelta(days=DAYS)
    since = int(start_time.timestamp() * 1000)
    end_ms = int(end_time.timestamp() * 1000)
    
    symbol_str = SYMBOL.replace("/", "")
    all_ohlcv = []
    
    while since < end_ms:
        url = f"https://api.binance.com/api/v3/klines?symbol={symbol_str}&interval={TIMEFRAME}&startTime={since}&limit=1000"
        try:
            resp = requests.get(url, timeout=10)
            data = resp.json()
            if not data or not isinstance(data, list):
                break
                
            all_ohlcv.extend(data)
            since = data[-1][0] + 1
            
            console.print(f"Fetched {len(all_ohlcv)} candles... (Latest: {datetime.fromtimestamp(data[-1][0]/1000)})")
            await asyncio.sleep(0.1)
        except Exception as e:
            console.print(f"[red]Error fetching: {e}[/red]")
            await asyncio.sleep(2)
            
    cleaned = []
    for k in all_ohlcv:
        cleaned.append([k[0], float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])])
        
    df = pd.DataFrame(cleaned, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
    df.set_index('timestamp', inplace=True)
    
    os.makedirs("data", exist_ok=True)
    df.to_csv(CSV_FILE)
    console.print(f"[green]Saved {len(df)} candles to {CSV_FILE}[/green]")
    return df

import re

BACKTEST_PROMPT = """You are an ICT/SMC crypto trading AI. Analyze the market data and decide whether to trade.

MARKET DATA:
Pair: {pair} | Price: {current_price} | LTF: {ltf}
HTF Trend: {htf_trend} | MTF Trend: {mtf_trend} | LTF Trend: {ltf_trend}
RSI(14): {rsi_info}
Supports: {supports}
Resistances: {resistances}
LTF FVG: {ltf_fvgs} | MTF FVG: {mtf_fvgs}
LTF OB: {ltf_obs} | MTF OB: {mtf_obs} | HTF OB: {htf_obs}

RULES:
- Only enter if confluence of trend + structure + POI (OB/FVG/S-R).
- TP1 must align with nearest S/R level. TP2 is the next one.
- SL below/above the structural swing + ATR buffer.
- If no clear setup, set confidence to 0.

Respond with ONLY this JSON (no extra text):
{{"direction":"long or short","entry_price":NUMBER,"stop_loss":NUMBER,"take_profit_1":NUMBER,"take_profit_2":NUMBER,"confidence":0-100,"reasoning":"one sentence"}}
"""

def _repair_json(raw: str) -> dict:
    """Try to extract key trading fields from truncated/malformed JSON via regex."""
    result = {}
    # Extract direction
    m = re.search(r'"direction"\s*:\s*"(long|short)"', raw, re.IGNORECASE)
    if m: result['direction'] = m.group(1).lower()
    # Extract numeric fields
    for key in ['entry_price', 'stop_loss', 'take_profit_1', 'take_profit_2', 'confidence']:
        m = re.search(rf'"{key}"\s*:\s*([\d.]+)', raw)
        if m:
            val = float(m.group(1))
            result[key] = int(val) if key == 'confidence' else val
    # Map take_profit_1 to tp1 for downstream compatibility
    if 'take_profit_1' in result:
        result['tp1'] = result['take_profit_1']
    if 'take_profit_2' in result:
        result['tp2'] = result['take_profit_2']
    return result if 'direction' in result and 'confidence' in result else None

async def ask_gemini(market_data: dict, retry_count=0) -> dict:
    """Queries Gemini 2.0 Flash with a compact backtester prompt."""
    prompt = BACKTEST_PROMPT.format(**{k: market_data.get(k, 'N/A') for k in [
        'pair', 'current_price', 'ltf', 'htf_trend', 'mtf_trend', 'ltf_trend',
        'rsi_info', 'supports', 'resistances', 'ltf_fvgs', 'mtf_fvgs',
        'ltf_obs', 'mtf_obs', 'htf_obs'
    ]})
    try:
        loop = asyncio.get_running_loop()
        
        def _call_gemini():
            try:
                return client.models.generate_content(
                    model='gemini-2.0-flash',
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction="You are an elite crypto trader AI. Respond ONLY with the requested JSON object.",
                        response_mime_type="application/json",
                        temperature=0.3,
                        max_output_tokens=512
                    )
                )
            except Exception as sdk_err:
                # Catch tenacity/SDK internal retries and re-raise as simple Exception
                raise RuntimeError(str(sdk_err))
            
        response = await loop.run_in_executor(None, _call_gemini)
        content = response.text or ""
        
        # Rate limit: 15 RPM = 1 request per 4 seconds
        await asyncio.sleep(4.5)
        
        # Try clean parse first
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Try regex repair for truncated JSON
            repaired = _repair_json(content)
            if repaired:
                return repaired
            raise ValueError(f"Unrepairable JSON: {content[:150]}")
                
    except Exception as e:
        error_str = str(e)
        if "429" in error_str or "quota" in error_str.lower() or "RESOURCE_EXHAUSTED" in error_str:
            if retry_count < 5:
                wait = 10 * (retry_count + 1)
                console.print(f"[yellow]Rate limit hit. Waiting {wait}s before retry {retry_count+1}/5...[/yellow]")
                await asyncio.sleep(wait)
                return await ask_gemini(market_data, retry_count + 1)
        console.print(f"[red]Gemini API Error: {error_str[:200]}[/red]")
        return None

def format_candles(df_slice):
    lines = []
    for dt, row in df_slice.iterrows():
        t = dt.strftime("%m-%d %H:%M")
        lines.append(f"{t} | O:{row['open']:.2f} H:{row['high']:.2f} L:{row['low']:.2f} C:{row['close']:.2f} V:{row['volume']:.1f}")
    return "\n".join(lines)

async def run_backtest():
    df = await fetch_historical_data()
    if len(df) < 300:
        console.print("[red]Not enough data.[/red]")
        return
        
    console.print(f"[cyan]Calculating baseline indicators for {len(df)} rows...[/cyan]")
    df['rsi'] = ta.rsi(df['close'], length=14)
    df = detect_order_blocks(df)
    df = detect_fvg(df)
    
    start_idx = 300
    total_rows = len(df)
    
    trades = []
    active_trade = None
    
    ai_calls = 0
    trade_count = 0
    win_count = 0
    loss_count = 0
    total_pnl = 0.0
    
    trade_log_file = "data/glm_trades.csv"
    with open(trade_log_file, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(["Close_Time", "Direction", "Result", "Entry", "SL", "TP1", "PnL_Pct", "Total_PnL"])
    
    # We will only recalculate S/R channels every 10 candles to save CPU time
    cached_sr = []
    
    console.print(f"[bold magenta]Starting Simulation from index {start_idx} to {total_rows}...[/bold magenta]")
    
    for i in range(start_idx, total_rows):
        current_time = df.index[i]
        current_row = df.iloc[i]
        
        if i % 500 == 0:
            console.print(f"[[cyan]PROGRESS[/cyan]] Processing candle {i}/{total_rows} ({current_time})...")
        
        # --- Trade Management (Walking Forward) ---
        if active_trade:
            entry = active_trade['entry']
            sl = active_trade['sl']
            tp1 = active_trade['tp1']
            direction = active_trade['direction']
            
            pnl_pct = 0
            closed = False
            
            if direction == 'long':
                if current_row['low'] <= sl: # Stop out
                    pnl_pct = (sl - entry) / entry * 100
                    closed = True
                    result = "LOSS 🔴"
                elif current_row['high'] >= tp1: # TP Hit
                    pnl_pct = (tp1 - entry) / entry * 100
                    closed = True
                    result = "WIN 🟢"
            else: # Short
                if current_row['high'] >= sl: # Stop out
                    pnl_pct = (entry - sl) / entry * 100
                    closed = True
                    result = "LOSS 🔴"
                elif current_row['low'] <= tp1: # TP Hit
                    pnl_pct = (entry - tp1) / entry * 100
                    closed = True
                    result = "WIN 🟢"
                    
            if closed:
                total_pnl += pnl_pct
                if pnl_pct > 0:
                    win_count += 1
                else:
                    loss_count += 1
                console.print(f"[{current_time}] Trade CLOSED | {direction.upper()} | {result} | PnL: {pnl_pct:.2f}% | Total: {total_pnl:.2f}%")
                
                # Log to CSV
                with open(trade_log_file, 'a', newline='') as f:
                    writer = csv.writer(f)
                    writer.writerow([current_time, direction.upper(), result, entry, sl, tp1, round(pnl_pct, 2), round(total_pnl, 2)])
                
                active_trade = None
                continue # Skip new analysis on the bar we exit
                
        # --- Signal Scanning ---
        # Don't scan if we are already in a trade to keep it simple
        if active_trade is None:
            # Slicing up to current bar to prevent lookahead
            hist_df = df.iloc[:i+1].copy()
            
            # Recalculate SR and OBs every hour (4 candles) for performance
            if i % 4 == 0:
                cached_sr = get_sr_channels(hist_df, loopback=290, max_channels=4)
                
            sr_supports = [s for s in cached_sr if s['center'] < current_row['close']]
            sr_resistances = [s for s in cached_sr if s['center'] >= current_row['close']]
            
            # Simple fast pre-filter: Only check AI if RSI is extreme OR price is near an SR
            rsi_val = current_row['rsi']
            is_hotspot = False
            if pd.notna(rsi_val) and (rsi_val < 35 or rsi_val > 65):
                is_hotspot = True
                
            # Check proximity to S/R
            min_dist = 999999
            for s in cached_sr:
                dist = abs(current_row['close'] - s['center']) / current_row['close'] * 100
                if dist < 0.5: # Within 0.5% of SR
                    is_hotspot = True
                    break
                    
            if not is_hotspot:
                continue
                
            # Prepare data for AI
            obs = get_active_obs(hist_df, lookback=100)
            fvgs = get_active_fvgs(hist_df, lookback=100)
            
            ltf_obs = [{"type": "bullish" if ob['direction']==1 else "bearish", "top": ob['top'], "bottom": ob['bottom']} for ob in obs[:3]]
            ltf_fvgs = [{"top": f['top'], "bottom": f['bottom']} for f in fvgs[:3]]
            
            rsi_note = "Overbought" if rsi_val > 70 else "Oversold" if rsi_val < 30 else "Neutral"
            rsi_str = f"{rsi_val:.1f} ({rsi_note})" if pd.notna(rsi_val) else "N/A"
            
            market_data = {
                "pair": SYMBOL,
                "market_type": "crypto",
                "ltf": TIMEFRAME,
                "mtf": "1h",
                "htf": "4h",
                "current_price": current_row['close'],
                "ltf_trend": "Bullish" if current_row['close'] > df['close'].iloc[i-20] else "Bearish",
                "mtf_trend": "Unknown",
                "htf_trend": "Unknown",
                "htf_bos_count": 0,
                "htf_choch_count": 0,
                "mtf_bos_count": 0,
                "mtf_choch_count": 0,
                "ltf_bos_count": 0,
                "ltf_choch_count": 0,
                "htf_swing_highs": "N/A",
                "htf_swing_lows": "N/A",
                "mtf_swing_highs": "N/A",
                "mtf_swing_lows": "N/A",
                "ltf_swing_highs": "N/A",
                "ltf_swing_lows": "N/A",
                "supports": [f"${s['center']:.2f}" for s in sr_supports],
                "resistances": [f"${s['center']:.2f}" for s in sr_resistances],
                "rsi_info": rsi_str,
                "ltf_fvgs": ltf_fvgs,
                "mtf_fvgs": [],
                "ltf_obs": ltf_obs,
                "mtf_obs": [],
                "htf_obs": [],
                "sellside_liq": 0,
                "buyside_liq": 0,
                "sweep_info": "None",
                "kill_zone_info": "N/A (Crypto)",
                "funding_rate_info": "N/A",
                "oi_trend_info": "N/A",
                "trading_concepts": "Focus on Breakout+Retest, SR bounce, FVG fill.",
                "recent_candles_ltf": format_candles(hist_df.iloc[-25:]),
                "recent_candles_mtf": "N/A",
                "volume_ratio": current_row['volume'] / (hist_df['volume'].iloc[-20:].mean() + 1e-9),
                "momentum": "Strong" if abs(current_row['close'] - current_row['open']) / current_row['open'] > 0.003 else "Weak",
                "previous_ai_note": "",
            }
            
            ai_calls += 1
            console.print(f"[{current_time}] Hotspot matched. Querying Gemini AI (Total Calls: {ai_calls})...")
                
            ai_result = await ask_gemini(market_data)
            
            if ai_result and ai_result.get("confidence", 0) >= 75:
                direction = ai_result.get("direction")
                entry = ai_result.get("entry_price")
                sl = ai_result.get("stop_loss")
                tp1 = ai_result.get("tp1") or ai_result.get("take_profit_1")
                
                # Legacy fallback: if take_profit is a list
                if not tp1:
                    tps = ai_result.get("take_profit", [])
                    if isinstance(tps, list) and tps:
                        tp1 = float(tps[0])
                
                if direction and entry and sl and tp1:
                    entry = float(entry)
                    sl = float(sl)
                    tp1 = float(tp1)
                    # Strict FOMO Check
                    body_pct = abs(current_row['close'] - current_row['open']) / current_row['open'] * 100
                    if body_pct > 0.30:
                        continue # Reject FOMO
                        
                    # Strict RR check
                    risk = abs(entry - sl)
                    reward = abs(tp1 - entry)
                    if risk > 0 and (reward / risk) >= 0.8:
                        active_trade = {
                            'direction': direction,
                            'entry': entry,
                            'sl': sl,
                            'tp1': tp1,
                            'time': current_time
                        }
                        trade_count += 1
                        reason = ai_result.get('reasoning', ai_result.get('trigger_reason', ''))
                        console.print(f"[bold green]>>> NEW SIGNAL: {direction.upper()} at {entry} | SL: {sl} | TP1: {tp1} | Reason: {reason}[/bold green]")
                        
    console.print("\n[bold cyan]=== BACKTEST COMPLETE ===[/bold cyan]")
    console.print(f"Total AI Queries: {ai_calls}")
    console.print(f"Total Trades Taken: {trade_count}")
    console.print(f"Wins: {win_count} | Losses: {loss_count}")
    if trade_count > 0:
        console.print(f"Win Rate: {(win_count/trade_count)*100:.1f}%")
    console.print(f"Total PnL: {total_pnl:.2f}%")

if __name__ == "__main__":
    asyncio.run(run_backtest())
