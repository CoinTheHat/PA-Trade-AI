"""
Twelve Data Exchange Connector — forex data via REST API.

Works on any platform (Linux, Windows, macOS). No MT5/Wine needed.
Free tier: 800 API calls/day, 8 requests/minute.

https://twelvedata.com/docs
"""

import asyncio
from datetime import datetime, timezone
from typing import Optional

import aiohttp
import pandas as pd

from core.utils import get_logger
from exchange.base_exchange import BaseExchange, OrderResult, Position, Ticker

logger = get_logger(__name__)

BASE_URL = "https://api.twelvedata.com"

# Twelve Data timeframe mapping
TD_TIMEFRAME_MAP = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "1h",
    "4h": "4h",
    "1d": "1day",
    "1w": "1week",
}

# Rate limiter: max 8 requests per minute (free tier)
# 8s interval = 7.5 req/min capacity, keeps us safely under 8/min average
_REQUEST_INTERVAL = 8.0  # seconds between requests

# OHLCV cache TTL per timeframe (seconds) — avoid redundant API calls
OHLCV_CACHE_TTL = {
    "1m": 55,      # just under 1 candle
    "5m": 240,     # 4 min
    "15m": 600,    # 10 min
    "30m": 1200,   # 20 min
    "1h": 1800,    # 30 min
    "4h": 7200,    # 2 hours
    "1d": 14400,   # 4 hours
    "1w": 43200,   # 12 hours
}


class TwelveDataExchange(BaseExchange):
    """Twelve Data exchange connector for forex data.

    Data-only provider — OHLCV and ticker supported.
    Trading operations (orders, positions) are not supported.
    Use signal_only mode with this connector.
    """

    name = "TwelveDataExchange"
    exchange_type = "forex"

    def __init__(self, config: Optional[dict] = None):
        self.config = config or {}
        self.api_key = self.config.get("api_key", "")
        self._session: Optional[aiohttp.ClientSession] = None
        self._connected = False
        self._last_request_time = 0.0
        self._rate_lock = asyncio.Lock()
        # OHLCV cache: {cache_key: (timestamp, DataFrame)}
        self._ohlcv_cache: dict[str, tuple[float, pd.DataFrame]] = {}

    async def _rate_limit(self) -> None:
        """Enforce rate limiting (8 req/min = 1 req per 7.5s)."""
        async with self._rate_lock:
            now = asyncio.get_running_loop().time()
            elapsed = now - self._last_request_time
            if elapsed < _REQUEST_INTERVAL:
                await asyncio.sleep(_REQUEST_INTERVAL - elapsed)
            self._last_request_time = asyncio.get_running_loop().time()

    async def _request(self, endpoint: str, params: dict) -> dict:
        """Make a rate-limited API request."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()

        await self._rate_limit()

        params["apikey"] = self.api_key
        url = f"{BASE_URL}/{endpoint}"

        try:
            async with self._session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                data = await resp.json()

                if "code" in data and data["code"] != 200:
                    raise ValueError(f"Twelve Data API error: {data.get('message', data)}")

                if data.get("status") == "error":
                    raise ValueError(f"Twelve Data error: {data.get('message', data)}")

                return data

        except aiohttp.ClientError as e:
            raise ConnectionError(f"Twelve Data request failed: {e}")

    async def connect(self) -> bool:
        """Verify API key by making a test request."""
        if not self.api_key:
            logger.error("Twelve Data API key not configured")
            return False

        try:
            self._session = aiohttp.ClientSession()

            # Test with a simple price request
            data = await self._request("price", {"symbol": "EUR/USD"})

            if "price" in data:
                self._connected = True
                logger.info(
                    "Connected to Twelve Data | EUR/USD: %s | Plan: free",
                    data["price"],
                )
                return True
            else:
                logger.error("Twelve Data test request failed: %s", data)
                return False

        except Exception as e:
            logger.error("Twelve Data connection failed: %s", e)
            return False

    async def disconnect(self) -> None:
        """Close HTTP session."""
        if self._session and not self._session.closed:
            await self._session.close()
        self._connected = False
        logger.info("Disconnected from Twelve Data")

    def _ensure_connected(self) -> None:
        if not self._connected:
            raise ConnectionError("Not connected to Twelve Data. Call connect() first.")

    def _convert_symbol(self, symbol: str) -> str:
        """Convert pair format for Twelve Data API.

        Twelve Data accepts: EUR/USD, GBP/USD, XAU/USD
        Our pairs.json uses: EURUSD, GBPUSD, XAUUSD
        """
        # If already has slash, return as-is
        if "/" in symbol:
            return symbol

        # Common forex pair splitting (6-char pairs: EURUSD -> EUR/USD)
        if len(symbol) == 6:
            return f"{symbol[:3]}/{symbol[3:]}"

        # XAU/USD, XAG/USD etc
        if symbol.startswith(("XAU", "XAG", "XPT")):
            return f"{symbol[:3]}/{symbol[3:]}"

        return symbol

    async def get_ohlcv(
        self, symbol: str, timeframe: str, limit: int = 500
    ) -> pd.DataFrame:
        """Fetch OHLCV data from Twelve Data (with cache)."""
        self._ensure_connected()

        td_tf = TD_TIMEFRAME_MAP.get(timeframe)
        if td_tf is None:
            raise ValueError(f"Unsupported timeframe: {timeframe}")

        # Check cache
        import time

        cache_key = f"{symbol}_{timeframe}"
        ttl = OHLCV_CACHE_TTL.get(timeframe, 300)
        now = time.time()

        cached = self._ohlcv_cache.get(cache_key)
        if cached is not None:
            cached_time, cached_df = cached
            if now - cached_time < ttl:
                logger.debug("Cache hit: %s %s (%.0fs old)", symbol, timeframe, now - cached_time)
                return cached_df.copy()

        td_symbol = self._convert_symbol(symbol)

        data = await self._request("time_series", {
            "symbol": td_symbol,
            "interval": td_tf,
            "outputsize": str(min(limit, 5000)),
            "order": "ASC",
        })

        values = data.get("values", [])
        if not values:
            raise ValueError(f"No OHLCV data for {symbol} {timeframe}")

        df = pd.DataFrame(values)

        # Convert types
        df["datetime"] = pd.to_datetime(df["datetime"], utc=True)
        df.set_index("datetime", inplace=True)
        df.index.name = "timestamp"

        for col in ["open", "high", "low", "close"]:
            df[col] = df[col].astype(float)

        # Twelve Data returns volume as string, forex volume may be absent
        if "volume" in df.columns:
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(float)
        else:
            df["volume"] = 0.0

        # Keep only standard OHLCV columns
        df = df[["open", "high", "low", "close", "volume"]]

        # Store in cache
        self._ohlcv_cache[cache_key] = (now, df.copy())

        # Evict expired entries
        expired = [k for k, (t, _) in self._ohlcv_cache.items() if now - t > max(OHLCV_CACHE_TTL.values())]
        for k in expired:
            del self._ohlcv_cache[k]

        logger.debug("Fetched %d candles for %s %s (TwelveData)", len(df), symbol, timeframe)
        return df

    async def get_ticker(self, symbol: str) -> Ticker:
        """Get current price from Twelve Data."""
        self._ensure_connected()

        td_symbol = self._convert_symbol(symbol)

        data = await self._request("price", {"symbol": td_symbol})

        price = float(data["price"])

        return Ticker(
            symbol=symbol,
            last=price,
            bid=price,  # Twelve Data free tier doesn't provide bid/ask
            ask=price,
            high=0.0,   # Not available in price endpoint
            low=0.0,
            volume=0.0,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

    async def get_balance(self) -> dict:
        """Not supported — Twelve Data is data-only."""
        return {
            "total": 0.0,
            "free": 0.0,
            "used": 0.0,
            "currency": "USD",
        }

    async def create_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        amount: float,
        price: Optional[float] = None,
        params: Optional[dict] = None,
    ) -> OrderResult:
        """Not supported — Twelve Data is data-only."""
        raise NotImplementedError(
            "TwelveDataExchange is data-only. Trading not supported. "
            "Use signal_only mode."
        )

    async def cancel_order(self, order_id: str, symbol: str) -> bool:
        """Not supported."""
        raise NotImplementedError("Trading not supported on TwelveDataExchange")

    async def get_open_positions(
        self, symbol: Optional[str] = None
    ) -> list[Position]:
        """Not supported — returns empty list."""
        return []

    async def close_position(
        self, symbol: str, amount_pct: float = 100.0
    ) -> OrderResult:
        """Not supported."""
        raise NotImplementedError("Trading not supported on TwelveDataExchange")

    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Not applicable for data-only connector."""
        return True

    async def health_check(self) -> bool:
        """Check API connectivity."""
        try:
            self._ensure_connected()
            data = await self._request("price", {"symbol": "EUR/USD"})
            return "price" in data
        except Exception:
            return False
