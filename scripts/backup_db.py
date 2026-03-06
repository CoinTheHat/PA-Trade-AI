"""
Backup all TradeAI PostgreSQL tables to JSON files.
Reads DATABASE_URL from config/.db_url
"""
import asyncio
import json
import os
from datetime import datetime, timezone, date

import asyncpg


BACKUP_DIR = os.path.join(os.path.dirname(__file__), "..", "backups")
TABLES = ["tracked_signals", "trades", "signals", "scan_logs"]


def _serialize(obj):
    """JSON serializer for non-standard types."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace")
    return str(obj)


async def main():
    with open(os.path.join(os.path.dirname(__file__), "..", "config", ".db_url"), "r") as f:
        url = f.read().strip()

    conn = await asyncpg.connect(url, ssl="require")
    print("Connected to PostgreSQL")

    # Create backup directory with timestamp
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(BACKUP_DIR, ts)
    os.makedirs(backup_path, exist_ok=True)
    print(f"Backup directory: {backup_path}\n")

    total_rows = 0
    for table in TABLES:
        try:
            rows = await conn.fetch(f"SELECT * FROM {table} ORDER BY id")
            count = len(rows)
            total_rows += count

            data = [dict(row) for row in rows]
            file_path = os.path.join(backup_path, f"{table}.json")
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(data, f, default=_serialize, ensure_ascii=False, indent=2)

            print(f"  {table}: {count} rows -> {table}.json")
        except Exception as e:
            print(f"  {table}: ERROR - {e}")

    await conn.close()
    print(f"\nBackup complete: {total_rows} total rows saved to {backup_path}")


if __name__ == "__main__":
    asyncio.run(main())
