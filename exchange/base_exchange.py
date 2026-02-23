"""
Abstract Base Exchange — all exchange connectors must subclass this.

Provides a unified interface for crypto (CCXT) and forex (MT5) exchanges.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd


@dataclass
class OrderResult:
    """Result of an order placement."""

    order_id: str
    symbol: str
    side: str  # 'buy' | 'sell'
    order_type: str  # 'limit' | 'market'
    price: float
    amount: float
    status: str  # 'open' | 'filled' | 'cancelled' | 'failed'
    fee: float = 0.0
    timestamp: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class Position:
    """Open position info."""

    symbol: str
    side: str  # 'long' | 'short'
    entry_price: float
    amount: float
    unrealized_pnl: float = 0.0
    leverage: int = 1
    liquidation_price: float = 0.0
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    timestamp: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class Ticker:
    """Current ticker data."""

    symbol: str
    last: float
    bid: float
    ask: float
    high: float
    low: float
    volume: float
    timestamp: str = ""


class BaseExchange(ABC):
    """Abstract base class for all exchange connectors.

    Subclass this and implement all abstract methods.
    The execution layer calls these methods for trading operations.
    """

    name: str = "BaseExchange"
    exchange_type: str = "unknown"  # 'crypto' | 'forex'

    @abstractmethod
    async def connect(self) -> bool:
        """Establish connection to the exchange.

        Returns:
            True if connected successfully.
        """
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        """Close connection to the exchange."""
        pass

    @abstractmethod
    async def get_ohlcv(
        self, symbol: str, timeframe: str, limit: int = 500
    ) -> pd.DataFrame:
        """Fetch OHLCV candle data.

        Args:
            symbol: Trading pair (e.g., 'BTC/USDT', 'EURUSD')
            timeframe: Candle timeframe (e.g., '15m', '1h', '4h')
            limit: Number of candles to fetch

        Returns:
            DataFrame with columns: open, high, low, close, volume
            and DatetimeIndex.
        """
        pass

    @abstractmethod
    async def get_balance(self) -> dict:
        """Get account balance.

        Returns:
            {'total': float, 'free': float, 'used': float, 'currency': str}
        """
        pass

    @abstractmethod
    async def create_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        amount: float,
        price: Optional[float] = None,
        params: Optional[dict] = None,
    ) -> OrderResult:
        """Place an order.

        Args:
            symbol: Trading pair
            side: 'buy' or 'sell'
            order_type: 'limit' or 'market'
            amount: Order size
            price: Limit price (required for limit orders)
            params: Exchange-specific parameters (SL, TP, etc.)

        Returns:
            OrderResult with order details.
        """
        pass

    @abstractmethod
    async def cancel_order(self, order_id: str, symbol: str) -> bool:
        """Cancel an open order.

        Returns:
            True if cancelled successfully.
        """
        pass

    @abstractmethod
    async def get_open_positions(
        self, symbol: Optional[str] = None
    ) -> list[Position]:
        """Get open positions.

        Args:
            symbol: Filter by symbol, or None for all.

        Returns:
            List of Position objects.
        """
        pass

    @abstractmethod
    async def close_position(
        self, symbol: str, amount_pct: float = 100.0
    ) -> OrderResult:
        """Close an open position.

        Args:
            symbol: Trading pair
            amount_pct: Percentage of position to close (100 = full)

        Returns:
            OrderResult for the closing order.
        """
        pass

    @abstractmethod
    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Set leverage for a symbol.

        Returns:
            True if set successfully.
        """
        pass

    @abstractmethod
    async def get_ticker(self, symbol: str) -> Ticker:
        """Get current ticker data.

        Returns:
            Ticker with last, bid, ask, high, low, volume.
        """
        pass

    # ── Derivatives data (crypto only, non-abstract) ─────────────────

    async def get_funding_rate(self, symbol: str) -> dict:
        """Get current funding rate for perpetual contracts.

        Returns:
            {symbol, funding_rate, funding_timestamp, estimated_rate}
        """
        raise NotImplementedError("Funding rates not supported on this exchange")

    async def get_funding_rate_history(
        self, symbol: str, limit: int = 100
    ) -> "pd.DataFrame":
        """Get historical funding rates.

        Returns:
            DataFrame with DatetimeIndex and 'funding_rate' column.
        """
        raise NotImplementedError("Funding rate history not supported on this exchange")

    async def get_open_interest_history(
        self, symbol: str, timeframe: str = "1h", limit: int = 100
    ) -> "pd.DataFrame":
        """Get historical open interest data.

        Returns:
            DataFrame with DatetimeIndex and 'open_interest' column.
        """
        raise NotImplementedError("Open interest history not supported on this exchange")

    # ── Health ─────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        """Check if the exchange connection is healthy.

        Default implementation tries to fetch ticker for a common pair.
        Override for custom health checks.
        """
        try:
            await self.get_balance()
            return True
        except Exception:
            return False
