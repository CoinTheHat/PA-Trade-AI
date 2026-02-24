"""
Quick script to truncate all TradeAI PostgreSQL tables.
Reads DATABASE_URL from config/.db_url
"""
import asyncio
import asyncpg

async def main():
    with open("config/.db_url", "r") as f:
        url = f.read().strip()
    
    conn = await asyncpg.connect(url)
    print("Connected to PostgreSQL")
    
    # Show counts before
    for table in ["tracked_signals", "trades", "signals", "scan_logs"]:
        count = await conn.fetchval(f"SELECT COUNT(*) FROM {table}")
        print(f"  {table}: {count} rows")
    
    await conn.execute("TRUNCATE tracked_signals, trades, signals, scan_logs RESTART IDENTITY CASCADE")
    print("\n✅ All tables truncated!")
    
    # Verify
    for table in ["tracked_signals", "trades", "signals", "scan_logs"]:
        count = await conn.fetchval(f"SELECT COUNT(*) FROM {table}")
        print(f"  {table}: {count} rows")
    
    await conn.close()

if __name__ == "__main__":
    asyncio.run(main())
