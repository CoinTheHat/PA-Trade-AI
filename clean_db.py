import asyncio
import asyncpg

async def main():
    url = "postgresql://postgres:dATNQwbYfPygDnqetjDsdCXYCmavSWdh@yamabiko.proxy.rlwy.net:11417/railway"
    try:
        conn = await asyncpg.connect(url, timeout=30)
        
        # We will delete all records in tracked_signals to flush the tokens
        print("Clearing 'tracked_signals' table...")
        result = await conn.execute("DELETE FROM tracked_signals")
        print(f"Result: {result}")
        
        await conn.close()
        print("Database cleanup complete.")
    except Exception as e:
        print(f"Failed to clean DB: {e}")

if __name__ == '__main__':
    asyncio.run(main())
