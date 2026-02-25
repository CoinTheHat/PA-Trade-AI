import asyncio
import asyncpg
import json

async def main():
    with open('config/.db_url', 'r') as f:
        url = f.read().strip()
    
    conn = await asyncpg.connect(url, timeout=30)
    
    r = await conn.fetchrow("SELECT pair, entry_price, signal_time, ai_analysis FROM tracked_signals WHERE pair = 'SOL/USDT' ORDER BY created_at DESC LIMIT 1")
    if r:
        print('SOL/USDT Analysis:')
        print(r['ai_analysis'])
    else:
        print("No SOL/USDT trade found in tracked_signals.")
        
    await conn.close()

if __name__ == '__main__':
    asyncio.run(main())
