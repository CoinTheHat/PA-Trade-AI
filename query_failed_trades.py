import asyncio
import asyncpg
import json

async def main():
    url = "postgresql://postgres:dATNQwbYfPygDnqetjDsdCXYCmavSWdh@yamabiko.proxy.rlwy.net:11417/railway"
    conn = await asyncpg.connect(url, timeout=30)
    
    query = """
    SELECT pair, direction, entry_price, stop_loss, take_profit, strategy_name, status, signal_time, pnl_pct, ai_analysis
    FROM tracked_signals 
    WHERE status = 'sl_hit' AND strategy_name = 'AI (Breakout + Retest)'
    ORDER BY signal_time DESC 
    LIMIT 5
    """
    rows = await conn.fetch(query)
    
    print(f"\nFound {len(rows)} recent SL hits for Breakout+Retest:")
    for r in rows:
        print("-" * 50)
        print(f"[{r['signal_time']}] {r['pair']} {r['direction']} | Entry: {r['entry_price']} | SL: {r['stop_loss']} | PnL: {r['pnl_pct']}%")
        print(f"TPs: {r['take_profit']}")
        print("AI Analysis & Confidence Breakdown:")
        try:
            ai = json.loads(r['ai_analysis']) if r['ai_analysis'] else {}
            print("  Analysis:", ai.get("analysis", ""))
            print("  Red Flags:", ai.get("red_flags", []))
            print("  Recommendation:", ai.get("recommendation", ""))
        except Exception as e:
            print("  Failed to parse AI Analysis:", e)
        
    await conn.close()

if __name__ == '__main__':
    asyncio.run(main())
