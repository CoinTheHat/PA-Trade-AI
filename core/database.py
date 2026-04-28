"""
Database Manager — async PostgreSQL connection pool via asyncpg.

Reads DATABASE_URL from environment variable (Railway injects this automatically).
Falls back gracefully if no DB is configured (JSON fallback mode).
"""

import json
import os
from typing import Optional

import asyncpg

from core.utils import get_logger

logger = get_logger(__name__)

# SQL schema for auto-creation
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS trades (
    id            TEXT PRIMARY KEY,
    pair          TEXT NOT NULL,
    direction     TEXT NOT NULL,
    entry_price   DOUBLE PRECISION,
    stop_loss     DOUBLE PRECISION,
    take_profit   JSONB,
    risk_reward   DOUBLE PRECISION,
    confidence    INTEGER,
    confidence_breakdown JSONB,
    strategy_name TEXT,
    trigger_reason TEXT,
    timeframe     TEXT,
    signal_time   TIMESTAMPTZ,
    status        TEXT DEFAULT 'signal',
    leverage      INTEGER,
    amount        DOUBLE PRECISION,
    order_id      TEXT,
    fill_price    DOUBLE PRECISION,
    fill_time     TIMESTAMPTZ,
    exit_price    DOUBLE PRECISION,
    exit_time     TIMESTAMPTZ,
    exit_reason   TEXT,
    pnl           DOUBLE PRECISION,
    pnl_pct       DOUBLE PRECISION,
    fees          DOUBLE PRECISION DEFAULT 0,
    metadata      JSONB,
    ai_analysis   JSONB,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);
CREATE INDEX IF NOT EXISTS idx_trades_pair ON trades(pair);
CREATE INDEX IF NOT EXISTS idx_trades_signal_time ON trades(signal_time);

CREATE TABLE IF NOT EXISTS signals (
    id            SERIAL PRIMARY KEY,
    pair          TEXT NOT NULL,
    direction     TEXT,
    strategy_name TEXT,
    confidence    INTEGER,
    entry_price   DOUBLE PRECISION,
    stop_loss     DOUBLE PRECISION,
    risk_reward   DOUBLE PRECISION,
    timeframe     TEXT,
    action        TEXT DEFAULT 'generated',
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS scan_logs (
    id            SERIAL PRIMARY KEY,
    cycle_number  INTEGER,
    pairs_scanned INTEGER,
    signals_found INTEGER,
    duration_ms   INTEGER,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tracked_signals (
    id            SERIAL PRIMARY KEY,
    pair          TEXT NOT NULL,
    direction     TEXT NOT NULL,
    entry_price   DOUBLE PRECISION NOT NULL,
    stop_loss     DOUBLE PRECISION NOT NULL,
    take_profit   JSONB NOT NULL,
    risk_reward   DOUBLE PRECISION,
    confidence    INTEGER,
    strategy_name TEXT,
    timeframe     TEXT,
    signal_time   TIMESTAMPTZ DEFAULT NOW(),
    status        TEXT DEFAULT 'active',
    tp1_hit_at    TIMESTAMPTZ,
    tp2_hit_at    TIMESTAMPTZ,
    sl_hit_at     TIMESTAMPTZ,
    exit_price    DOUBLE PRECISION,
    pnl_pct       DOUBLE PRECISION,
    highest_rr    DOUBLE PRECISION DEFAULT 0,
    confidence_breakdown JSONB,
    ai_analysis   JSONB,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ts_status ON tracked_signals(status);
CREATE INDEX IF NOT EXISTS idx_ts_pair ON tracked_signals(pair);

CREATE TABLE IF NOT EXISTS filtered_signals (
    id            SERIAL PRIMARY KEY,
    pair          TEXT NOT NULL,
    concept       TEXT NOT NULL,
    direction     TEXT NOT NULL,
    score         INTEGER,
    risk_reward   DOUBLE PRECISION,
    entry_price   DOUBLE PRECISION,
    stop_loss     DOUBLE PRECISION,
    take_profit   JSONB,
    reason        TEXT,
    confirmation  TEXT,
    timeframe     TEXT,
    outcome       TEXT DEFAULT 'pending',
    outcome_at    TIMESTAMPTZ,
    outcome_price DOUBLE PRECISION,
    highest_rr    DOUBLE PRECISION DEFAULT 0,
    pnl_pct       DOUBLE PRECISION DEFAULT 0,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fs_created ON filtered_signals(created_at);
CREATE INDEX IF NOT EXISTS idx_fs_concept ON filtered_signals(concept);
CREATE INDEX IF NOT EXISTS idx_fs_outcome ON filtered_signals(outcome);

CREATE TABLE IF NOT EXISTS position_trail_state (
    symbol        TEXT PRIMARY KEY,
    state         JSONB NOT NULL,
    updated_at    TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pts_updated ON position_trail_state(updated_at);
"""

# Migration SQL for existing tables (safe to run multiple times)
# NOTE: No SQL comments (--) allowed! Parser splits by ";" and skips lines starting with "--"
_MIGRATION_SQL = """
ALTER TABLE tracked_signals ADD COLUMN IF NOT EXISTS confidence_breakdown JSONB;
ALTER TABLE tracked_signals ADD COLUMN IF NOT EXISTS ai_analysis JSONB;
ALTER TABLE tracked_signals ADD COLUMN IF NOT EXISTS chart_data BYTEA;
ALTER TABLE tracked_signals ADD COLUMN IF NOT EXISTS tp_mid_hit_at TIMESTAMPTZ;
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS take_profit JSONB;
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS outcome TEXT DEFAULT 'pending';
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS outcome_at TIMESTAMPTZ;
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS outcome_price DOUBLE PRECISION;
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS highest_rr DOUBLE PRECISION DEFAULT 0;
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS pnl_pct DOUBLE PRECISION DEFAULT 0;
UPDATE filtered_signals SET pnl_pct = -1.0 WHERE outcome = 'sl_hit' AND pnl_pct != -1.0;
UPDATE filtered_signals SET pnl_pct = 0.27 WHERE outcome IN ('tp1_hit', 'be_exit') AND pnl_pct != 0.27;
UPDATE filtered_signals SET pnl_pct = 1.94 WHERE outcome = 'tp2_hit' AND pnl_pct != 1.94;
DELETE FROM filtered_signals WHERE created_at < NOW() - INTERVAL '30 days';
ALTER TABLE filtered_signals ADD COLUMN IF NOT EXISTS metadata JSONB;
"""


class DatabaseManager:
    """Async PostgreSQL connection pool manager."""

    def __init__(self, database_url: Optional[str] = None):
        self.database_url = database_url or os.environ.get("DATABASE_URL", "")
        self._pool: Optional[asyncpg.Pool] = None

    @property
    def is_configured(self) -> bool:
        return bool(self.database_url)

    @property
    def is_connected(self) -> bool:
        return self._pool is not None and not self._pool._closed

    async def connect(self) -> bool:
        """Connect to PostgreSQL and create pool."""
        if not self.is_configured:
            logger.warning("DATABASE_URL not set — running without database")
            return False

        try:
            self._pool = await asyncpg.create_pool(
                self.database_url,
                min_size=2,
                max_size=10,
                command_timeout=30,
                ssl="require",
            )
            logger.info("Connected to PostgreSQL (pool: 2-10)")
            return True
        except Exception as e:
            logger.error("Failed to connect to PostgreSQL: %s", e)
            self._pool = None
            return False

    async def disconnect(self) -> None:
        """Close the connection pool."""
        if self._pool:
            await self._pool.close()
            self._pool = None
            logger.info("Disconnected from PostgreSQL")

    async def ensure_tables(self) -> None:
        """Create tables if they don't exist, then run migrations."""
        if not self._pool:
            return
        try:
            # Step 1: Run migrations FIRST to add missing columns
            # (must happen before CREATE INDEX which references new columns)
            for stmt in _MIGRATION_SQL.strip().split(";"):
                stmt = stmt.strip()
                if not stmt or stmt.startswith("--"):
                    continue
                try:
                    await self._pool.execute(stmt + ";")
                except Exception:
                    pass  # table might not exist yet, that's OK

            # Step 2: Create tables + indexes (safe if tables/columns already exist)
            await self._pool.execute(_SCHEMA_SQL)
            logger.info("Database tables ensured")
        except Exception as e:
            logger.error("Failed to create tables: %s", e)

    async def _ensure_pool(self) -> None:
        """Reconnect if the pool is closed or missing."""
        if self._pool is not None and not self._pool._closed:
            return
        if not self.is_configured:
            raise ConnectionError("DATABASE_URL not set")
        logger.warning("DB pool lost — attempting reconnect...")
        self._pool = None
        ok = await self.connect()
        if not ok:
            raise ConnectionError("Database reconnect failed")
        logger.info("DB reconnected successfully")

    async def execute(self, query: str, *args) -> str:
        """Execute a query (INSERT/UPDATE/DELETE)."""
        await self._ensure_pool()
        return await self._pool.execute(query, *args)

    async def fetch(self, query: str, *args) -> list[asyncpg.Record]:
        """Fetch multiple rows."""
        await self._ensure_pool()
        return await self._pool.fetch(query, *args)

    async def fetch_one(self, query: str, *args) -> Optional[asyncpg.Record]:
        """Fetch a single row."""
        await self._ensure_pool()
        return await self._pool.fetchrow(query, *args)

    async def fetch_val(self, query: str, *args):
        """Fetch a single value."""
        await self._ensure_pool()
        return await self._pool.fetchval(query, *args)
