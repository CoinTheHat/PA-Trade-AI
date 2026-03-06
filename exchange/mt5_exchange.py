"""
MetaTrader 5 Exchange Connector — forex trading via MT5 Python API.

Windows-only. Requires MetaTrader 5 terminal installed and running.
"""

import asyncio
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from core.utils import get_logger
from exchange.base_exchange import BaseExchange, OrderResult, Position, Ticker

logger = get_logger(__name__)

# MT5 timeframe mapping
MT5_TIMEFRAME_MAP = {
    "1m": "TIMEFRAME_M1",
    "5m": "TIMEFRAME_M5",
    "15m": "TIMEFRAME_M15",
    "30m": "TIMEFRAME_M30",
    "1h": "TIMEFRAME_H1",
    "4h": "TIMEFRAME_H4",
    "1d": "TIMEFRAME_D1",
    "1w": "TIMEFRAME_W1",
}


def _get_mt5():
    """Lazy import MetaTrader5 (Windows-only)."""
    try:
        import MetaTrader5 as mt5

        return mt5
    except ImportError:
        raise ImportError(
            "MetaTrader5 package not available. "
            "Install it with: pip install MetaTrader5 (Windows only)"
        )


class MT5Exchange(BaseExchange):
    """MetaTrader 5 exchange connector for forex trading.

    Requires MT5 terminal installed and running on Windows.
    """

    name = "MT5Exchange"
    exchange_type = "forex"

    def __init__(self, config: Optional[dict] = None):
        self.config = config or {}
        self._connected = False
        self._mt5 = None

    async def connect(self) -> bool:
        """Initialize MT5 connection."""
        try:
            mt5 = _get_mt5()
            self._mt5 = mt5

            # Run MT5 init in thread pool (blocking call)
            loop = asyncio.get_running_loop()
            initialized = await loop.run_in_executor(None, self._init_mt5)

            if not initialized:
                error = mt5.last_error()
                logger.error("MT5 initialization failed: %s", error)
                return False

            self._connected = True

            # Get account info
            account_info = await loop.run_in_executor(None, mt5.account_info)
            if account_info:
                logger.info(
                    "Connected to MT5 | Account: %s | Server: %s | Balance: %.2f %s",
                    account_info.login,
                    account_info.server,
                    account_info.balance,
                    account_info.currency,
                )

            return True

        except Exception as e:
            logger.error("MT5 connection failed: %s", e)
            return False

    def _init_mt5(self) -> bool:
        """Blocking MT5 initialization."""
        mt5 = self._mt5

        path = self.config.get("terminal_path")
        login = self.config.get("login")
        password = self.config.get("password")
        server = self.config.get("server")

        kwargs = {}
        if path:
            kwargs["path"] = path
        if login:
            kwargs["login"] = int(login)
        if password:
            kwargs["password"] = password
        if server:
            kwargs["server"] = server

        return mt5.initialize(**kwargs)

    async def disconnect(self) -> None:
        """Shutdown MT5 connection."""
        if self._mt5 and self._connected:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._mt5.shutdown)
            self._connected = False
            logger.info("Disconnected from MT5")

    def _ensure_connected(self) -> None:
        if not self._connected or self._mt5 is None:
            raise ConnectionError("Not connected to MT5. Call connect() first.")

    def _get_mt5_timeframe(self, timeframe: str):
        """Convert string timeframe to MT5 constant."""
        tf_name = MT5_TIMEFRAME_MAP.get(timeframe)
        if tf_name is None:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        return getattr(self._mt5, tf_name)

    async def get_ohlcv(
        self, symbol: str, timeframe: str, limit: int = 500
    ) -> pd.DataFrame:
        """Fetch OHLCV data from MT5."""
        self._ensure_connected()

        mt5 = self._mt5
        mt5_tf = self._get_mt5_timeframe(timeframe)

        loop = asyncio.get_running_loop()
        rates = await loop.run_in_executor(
            None, lambda: mt5.copy_rates_from_pos(symbol, mt5_tf, 0, limit)
        )

        if rates is None or len(rates) == 0:
            error = mt5.last_error()
            raise ValueError(f"No OHLCV data for {symbol} {timeframe}: {error}")

        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df.rename(
            columns={
                "time": "timestamp",
                "tick_volume": "volume",
            },
            inplace=True,
        )
        df.set_index("timestamp", inplace=True)

        # Keep only standard OHLCV columns
        df = df[["open", "high", "low", "close", "volume"]]

        logger.debug("Fetched %d candles for %s %s (MT5)", len(df), symbol, timeframe)
        return df

    async def get_balance(self) -> dict:
        """Get MT5 account balance."""
        self._ensure_connected()

        loop = asyncio.get_running_loop()
        info = await loop.run_in_executor(None, self._mt5.account_info)

        if info is None:
            raise ConnectionError("Failed to get MT5 account info")

        return {
            "total": float(info.balance),
            "free": float(info.margin_free),
            "used": float(info.margin),
            "currency": info.currency,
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
        """Place an order via MT5."""
        self._ensure_connected()
        mt5 = self._mt5
        params = params or {}

        # Get symbol info for filling
        loop = asyncio.get_running_loop()
        symbol_info = await loop.run_in_executor(
            None, lambda: mt5.symbol_info(symbol)
        )

        if symbol_info is None:
            return OrderResult(
                order_id="",
                symbol=symbol,
                side=side,
                order_type=order_type,
                price=price or 0.0,
                amount=amount,
                status="failed",
                raw={"error": f"Symbol {symbol} not found"},
            )

        # Determine order type
        if order_type == "market":
            mt5_type = mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL
            tick = await loop.run_in_executor(
                None, lambda: mt5.symbol_info_tick(symbol)
            )
            fill_price = tick.ask if side == "buy" else tick.bid
        else:
            mt5_type = (
                mt5.ORDER_TYPE_BUY_LIMIT
                if side == "buy"
                else mt5.ORDER_TYPE_SELL_LIMIT
            )
            fill_price = price

        request = {
            "action": mt5.TRADE_ACTION_DEAL if order_type == "market" else mt5.TRADE_ACTION_PENDING,
            "symbol": symbol,
            "volume": float(amount),
            "type": mt5_type,
            "price": fill_price,
            "deviation": params.get("deviation", 20),
            "magic": params.get("magic", 234000),
            "comment": params.get("comment", "TradeAI"),
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }

        # Add SL/TP if provided
        if params.get("stop_loss"):
            request["sl"] = float(params["stop_loss"])
        if params.get("take_profit"):
            request["tp"] = float(params["take_profit"])

        result = await loop.run_in_executor(
            None, lambda: mt5.order_send(request)
        )

        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            error_msg = result.comment if result else "Unknown error"
            retcode = result.retcode if result else -1
            logger.error(
                "MT5 order failed: %s %s %s | retcode=%d | %s",
                symbol, side, order_type, retcode, error_msg,
            )
            return OrderResult(
                order_id="",
                symbol=symbol,
                side=side,
                order_type=order_type,
                price=fill_price or 0.0,
                amount=amount,
                status="failed",
                raw={"retcode": retcode, "comment": error_msg},
            )

        order_result = OrderResult(
            order_id=str(result.order),
            symbol=symbol,
            side=side,
            order_type=order_type,
            price=float(result.price),
            amount=float(result.volume),
            status="filled" if order_type == "market" else "open",
            timestamp=datetime.now(timezone.utc).isoformat(),
            raw=result._asdict() if hasattr(result, "_asdict") else {},
        )

        logger.info(
            "MT5 order placed: %s %s %s %.2f @ %.5f | id=%s",
            symbol, side, order_type, amount, order_result.price, order_result.order_id,
        )

        return order_result

    async def cancel_order(self, order_id: str, symbol: str) -> bool:
        """Cancel a pending MT5 order."""
        self._ensure_connected()
        mt5 = self._mt5

        request = {
            "action": mt5.TRADE_ACTION_REMOVE,
            "order": int(order_id),
        }

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None, lambda: mt5.order_send(request)
        )

        if result and result.retcode == mt5.TRADE_RETCODE_DONE:
            logger.info("MT5 order cancelled: %s", order_id)
            return True

        logger.error("Failed to cancel MT5 order %s: %s", order_id, result)
        return False

    async def get_open_positions(
        self, symbol: Optional[str] = None
    ) -> list[Position]:
        """Get open MT5 positions."""
        self._ensure_connected()
        mt5 = self._mt5

        loop = asyncio.get_running_loop()

        if symbol:
            positions = await loop.run_in_executor(
                None, lambda: mt5.positions_get(symbol=symbol)
            )
        else:
            positions = await loop.run_in_executor(
                None, mt5.positions_get
            )

        if positions is None:
            return []

        result = []
        for pos in positions:
            side = "long" if pos.type == mt5.ORDER_TYPE_BUY else "short"
            result.append(
                Position(
                    symbol=pos.symbol,
                    side=side,
                    entry_price=float(pos.price_open),
                    amount=float(pos.volume),
                    unrealized_pnl=float(pos.profit),
                    leverage=1,  # MT5 uses margin, not explicit leverage
                    liquidation_price=0.0,
                    stop_loss=float(pos.sl) if pos.sl > 0 else None,
                    take_profit=float(pos.tp) if pos.tp > 0 else None,
                    timestamp=datetime.fromtimestamp(
                        pos.time, tz=timezone.utc
                    ).isoformat(),
                    raw=pos._asdict(),
                )
            )

        logger.debug("Found %d MT5 positions", len(result))
        return result

    async def close_position(
        self, symbol: str, amount_pct: float = 100.0
    ) -> OrderResult:
        """Close an MT5 position."""
        self._ensure_connected()
        mt5 = self._mt5

        positions = await self.get_open_positions(symbol)
        if not positions:
            logger.warning("No MT5 position found for %s", symbol)
            return OrderResult(
                order_id="",
                symbol=symbol,
                side="",
                order_type="market",
                price=0.0,
                amount=0.0,
                status="failed",
                raw={"error": "No position found"},
            )

        pos = positions[0]
        close_amount = pos.amount * (amount_pct / 100.0)
        close_side = "sell" if pos.side == "long" else "buy"

        return await self.create_order(
            symbol=symbol,
            side=close_side,
            order_type="market",
            amount=close_amount,
            params={"comment": "TradeAI close"},
        )

    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """MT5 doesn't use explicit leverage setting.

        Leverage is determined by account type and broker settings.
        """
        logger.debug(
            "MT5 leverage is broker-controlled. Ignoring set_leverage(%s, %d)",
            symbol,
            leverage,
        )
        return True

    async def get_ticker(self, symbol: str) -> Ticker:
        """Get current tick data from MT5."""
        self._ensure_connected()
        mt5 = self._mt5

        loop = asyncio.get_running_loop()
        tick = await loop.run_in_executor(
            None, lambda: mt5.symbol_info_tick(symbol)
        )

        if tick is None:
            raise ValueError(f"No tick data for {symbol}")

        # Get daily high/low from symbol info
        info = await loop.run_in_executor(
            None, lambda: mt5.symbol_info(symbol)
        )

        return Ticker(
            symbol=symbol,
            last=float(tick.last) if tick.last > 0 else float(tick.bid),
            bid=float(tick.bid),
            ask=float(tick.ask),
            high=float(info.session_high) if info else 0.0,
            low=float(info.session_low) if info else 0.0,
            volume=float(info.session_volume) if info else 0.0,
            timestamp=datetime.fromtimestamp(
                tick.time, tz=timezone.utc
            ).isoformat(),
        )

    async def health_check(self) -> bool:
        """Check MT5 terminal connection."""
        try:
            self._ensure_connected()
            loop = asyncio.get_running_loop()
            info = await loop.run_in_executor(None, self._mt5.terminal_info)
            return info is not None and info.connected
        except Exception:
            return False
