"""
CCXT Exchange Connector — unified crypto exchange interface.

Supports Binance, Bybit, Bitget, OKX through the CCXT library.
Reads configuration from config/exchanges.json.
"""

import asyncio
import os
import time
from datetime import datetime, timezone
from typing import Optional

import ccxt.async_support as ccxt
import pandas as pd

from core.utils import get_logger, load_json_config
from core.rate_limiter import create_exchange_limiter, RateLimiter
from exchange.base_exchange import BaseExchange, OrderResult, Position, Ticker

logger = get_logger(__name__)

# ── Cache TTL constants ──
OHLCV_CACHE_TTL = 300  # 5 minutes (default)
# Per-timeframe cache TTL — shorter for small candles (outcome checks use 1m)
_OHLCV_CACHE_TTL_BY_TF = {
    "1m": 10,
    "5m": 60,
}
ACCOUNT_CACHE_TTL = 15  # 15 seconds


def _sf(v, default=0.0) -> float:
    """Safe float conversion — handles None, dict, list, and bad strings."""
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default
FUNDING_CACHE_TTL = 60  # 1 minute
OI_CACHE_TTL = 300  # 5 minutes

# ── OHLCV limits per TF (reduce payload for higher TFs) ──
OHLCV_LIMITS = {
    "1m": 500, "5m": 1000, "15m": 960, "30m": 300,
    "1h": 300, "4h": 200, "1d": 150, "1w": 100,
}

# CCXT timeframe mapping
TIMEFRAME_MAP = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
    "1w": "1w",
}


class CCXTExchange(BaseExchange):
    """CCXT-based exchange connector for crypto trading.

    Supports futures/swap markets with leverage, SL/TP orders.
    """

    name = "CCXTExchange"
    exchange_type = "crypto"

    def __init__(
        self,
        exchange_id: str = "binance",
        config_path: str = "config/exchanges.json",
    ):
        self.exchange_id = exchange_id.lower()
        self.config_path = config_path
        self.exchange: Optional[ccxt.Exchange] = None
        self._config: dict = {}
        self._rate_limiter: Optional[RateLimiter] = None

        # ── Instance-level caches ──
        self._ohlcv_cache: dict[str, tuple[float, pd.DataFrame]] = {}
        self._balance_cache: tuple[float, dict] = (0.0, {})
        self._positions_cache: tuple[float, list] = (0.0, [])
        self._resolved_log: set[str] = set()  # Log each symbol resolve once
        self._funding_cache: dict[str, tuple[float, dict]] = {}
        self._oi_cache: dict[str, tuple[float, pd.DataFrame]] = {}
        self._cache_lock = asyncio.Lock()
        self._position_mode_set = False  # Bitget mode init flag
        # Bitget hedge mode (account-level): default True since user runs Algola
        # alongside this bot, and Algola requires hedge mode. In hedge mode every
        # order needs holdSide (long/short) and tradeSide (open/close). Override
        # via env BITGET_HEDGE_MODE=false if account is in one-way mode.
        self._bitget_hedge_mode = (
            os.environ.get("BITGET_HEDGE_MODE", "true").lower() in ("1", "true", "yes")
        )

    def _load_config(self) -> dict:
        """Load exchange-specific config from exchanges.json (env vars override)."""
        try:
            all_config = load_json_config(self.config_path)
            exchanges = all_config.get("exchanges", {})
            if self.exchange_id in exchanges:
                return exchanges[self.exchange_id]
        except Exception:
            pass

        # Fallback: env variables only (no config file needed)
        _eid = self.exchange_id.upper()
        if os.environ.get(f"{_eid}_API_KEY"):
            logger.info("Using env variables for %s (no exchanges.json)", self.exchange_id)
            return {"market_type": "swap", "sandbox": False}

        raise ValueError(
            f"Exchange '{self.exchange_id}' not found in {self.config_path} "
            f"and no {_eid}_API_KEY env variable set."
        )

    async def connect(self) -> bool:
        """Connect to the exchange via CCXT."""
        try:
            self._config = self._load_config()

            exchange_class = getattr(ccxt, self.exchange_id, None)
            if exchange_class is None:
                raise ValueError(f"CCXT does not support exchange: {self.exchange_id}")

            # Build CCXT options — env variables override config file
            _eid = self.exchange_id.upper()
            options = {
                "apiKey": os.environ.get(f"{_eid}_API_KEY", self._config.get("api_key", "")),
                "secret": os.environ.get(f"{_eid}_API_SECRET", self._config.get("api_secret", "")),
                "enableRateLimit": True,
                "options": {
                    "defaultType": self._config.get("market_type", "swap"),
                },
            }

            # Sandbox mode
            if self._config.get("sandbox", True):
                options["sandbox"] = True

            # Password (for some exchanges like OKX, Bitget)
            _pw = os.environ.get(f"{_eid}_PASSWORD", self._config.get("password", ""))
            if _pw:
                options["password"] = _pw

            self.exchange = exchange_class(options)

            # Load markets
            await self.exchange.load_markets()

            # Initialize rate limiter
            self._rate_limiter = create_exchange_limiter(self.exchange_id)

            logger.info(
                "Connected to %s (%s) | sandbox=%s | markets=%d | rate_limit=%d/%ds",
                self.exchange_id,
                self._config.get("market_type", "swap"),
                self._config.get("sandbox", True),
                len(self.exchange.markets),
                self._rate_limiter.max_requests,
                int(self._rate_limiter.time_window),
            )
            return True

        except Exception as e:
            logger.error("Failed to connect to %s: %s", self.exchange_id, e)
            return False

    async def disconnect(self) -> None:
        """Close the CCXT exchange connection."""
        if self.exchange:
            await self.exchange.close()
            logger.info("Disconnected from %s", self.exchange_id)
            self.exchange = None

    def _ensure_connected(self) -> None:
        """Raise if not connected."""
        if self.exchange is None:
            raise ConnectionError(
                f"Not connected to {self.exchange_id}. Call connect() first."
            )

    def _hedge_params(self, side: str, reduce_only: bool) -> dict:
        """Compute Bitget v2 hedge-mode params from (side, reduceOnly).

        In hedge mode every order needs:
          - holdSide: 'long' or 'short' (the position's side this order targets)
          - tradeSide: 'open' or 'close' (whether opening or closing)

        Derivation:
          reduce_only=True (close): side='sell'→close long, side='buy'→close short
          reduce_only=False (open): side='buy'→open long,  side='sell'→open short

        Returns {} if hedge mode is off or exchange isn't Bitget.
        """
        if not self._bitget_hedge_mode or self.exchange_id != "bitget":
            return {}
        if reduce_only:
            hold_side = "long" if side == "sell" else "short"
            trade_side = "close"
        else:
            hold_side = "long" if side == "buy" else "short"
            trade_side = "open"
        return {"holdSide": hold_side, "tradeSide": trade_side}

    def _resolve_symbol(self, symbol: str) -> str:
        """Resolve a clean symbol to exchange market symbol.

        Handles swap market suffix (e.g., BTC/USDT → BTC/USDT:USDT on Bitget).
        Swap/futures is preferred over spot when defaultType is swap.
        """
        # Try swap format FIRST: SYMBOL:QUOTE (futures/perpetual)
        if "/" in symbol and ":" not in symbol:
            quote = symbol.split("/")[1]
            swap_symbol = f"{symbol}:{quote}"
            if swap_symbol in self.exchange.markets:
                return swap_symbol

        if symbol in self.exchange.markets:
            return symbol

        return symbol

    async def get_ohlcv(
        self, symbol: str, timeframe: str, limit: int = 0
    ) -> pd.DataFrame:
        """Fetch OHLCV data from exchange with caching and rate limiting.

        Args:
            symbol: Trading pair
            timeframe: Candle timeframe
            limit: Number of candles. 0 = use smart default per TF.
        """
        self._ensure_connected()

        # Smart limit: use optimized defaults per TF if not specified
        if limit == 0:
            limit = OHLCV_LIMITS.get(timeframe, 300)

        # ── Cache check ──
        cache_key = f"{symbol}:{timeframe}:{limit}"
        now = time.time()
        if cache_key in self._ohlcv_cache:
            cached_time, cached_df = self._ohlcv_cache[cache_key]
            ttl = _OHLCV_CACHE_TTL_BY_TF.get(timeframe, OHLCV_CACHE_TTL)
            if now - cached_time < ttl:
                return cached_df.copy()

        # ── Rate limit ──
        if self._rate_limiter:
            await self._rate_limiter.acquire()

        tf = TIMEFRAME_MAP.get(timeframe, timeframe)
        resolved = self._resolve_symbol(symbol)

        # Log resolved symbol once per symbol to verify futures vs spot
        if symbol not in self._resolved_log:
            self._resolved_log.add(symbol)
            mkt = self.exchange.markets.get(resolved, {})
            logger.info("RESOLVE: %s → %s (type=%s)", symbol, resolved, mkt.get("type", "?"))

        # Retry with exponential backoff for transient errors (502, network, timeout)
        max_retries = 3
        last_exc = None
        for attempt in range(1, max_retries + 1):
            try:
                ohlcv = await self.exchange.fetch_ohlcv(resolved, tf, limit=limit)
                break
            except (
                ccxt.NetworkError,
                ccxt.ExchangeNotAvailable,
                ccxt.RequestTimeout,
            ) as e:
                last_exc = e
                if attempt < max_retries:
                    wait = 2 ** attempt  # 2s, 4s
                    logger.warning(
                        "Transient error fetching %s %s (attempt %d/%d), retrying in %ds: %s",
                        symbol, timeframe, attempt, max_retries, wait, type(e).__name__,
                    )
                    await asyncio.sleep(wait)
                    if self._rate_limiter:
                        await self._rate_limiter.acquire()
                else:
                    logger.error(
                        "Failed to fetch OHLCV %s %s after %d attempts: %s",
                        symbol, timeframe, max_retries, e,
                    )
                    raise
            except Exception as e:
                logger.error("Failed to fetch OHLCV %s %s: %s", symbol, timeframe, e)
                raise

        if not ohlcv:
            raise ValueError(f"No OHLCV data returned for {symbol} {timeframe}")

        df = pd.DataFrame(
            ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"]
        )
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)

        # ── Store in cache ──
        self._ohlcv_cache[cache_key] = (now, df)

        # ── Evict old cache entries (prevent memory leak) ──
        if len(self._ohlcv_cache) > 500:
            expired_keys = [k for k, (t, _) in self._ohlcv_cache.items() if now - t > OHLCV_CACHE_TTL]
            for k in expired_keys:
                del self._ohlcv_cache[k]

        logger.debug(
            "Fetched %d candles for %s %s (cache=%d entries)",
            len(df), symbol, timeframe, len(self._ohlcv_cache),
        )
        return df

    async def get_balance(self) -> dict:
        """Get account balance (USDT) with caching."""
        self._ensure_connected()

        async with self._cache_lock:
            # Cache check
            now = time.time()
            cached_time, cached_data = self._balance_cache
            if cached_data and now - cached_time < ACCOUNT_CACHE_TTL:
                return cached_data

            if self._rate_limiter:
                await self._rate_limiter.acquire()

            try:
                balance = await self.exchange.fetch_balance()
            except Exception as e:
                logger.error("Failed to fetch balance from %s: %s", self.exchange_id, e)
                raise

            usdt = balance.get("USDT", balance.get("total", {}))

            result = {
                "total": _sf(usdt.get("total") if isinstance(usdt, dict) else None),
                "free": _sf(usdt.get("free") if isinstance(usdt, dict) else None),
                "used": _sf(usdt.get("used") if isinstance(usdt, dict) else None),
                "currency": "USDT",
            }

            self._balance_cache = (now, result)
            return result

    async def create_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        amount: float,
        price: Optional[float] = None,
        params: Optional[dict] = None,
    ) -> OrderResult:
        """Place an order on the exchange."""
        self._ensure_connected()

        resolved = self._resolve_symbol(symbol)
        params = params or {}

        # Bitget: CCXT defaults marginMode=crossed per-order if not set, which
        # OVERRIDES the account-level set_margin_mode. Force isolated here so
        # every order opens in isolated mode regardless of account default.
        # See: github.com/ccxt/ccxt PR #21517, issue #21435.
        if self.exchange_id == "bitget":
            params.setdefault("marginMode", "isolated")

        # Hedge mode: inject holdSide + tradeSide. We do NOT call set_position_mode
        # — the account-wide mode is set by the user from Bitget UI (one-way for
        # solo bot, hedge when Algola is also running). Just adapt our orders to
        # the configured mode (BITGET_HEDGE_MODE env, default True).
        reduce_only_flag = bool(params.get("reduceOnly")) or bool(params.get("reduce_only"))
        for k, v in self._hedge_params(side, reduce_only_flag).items():
            params.setdefault(k, v)

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        try:
            result = await self.exchange.create_order(
                symbol=resolved,
                type=order_type,
                side=side,
                amount=amount,
                price=price,
                params=params,
            )
        except Exception as e:
            logger.error(
                "Failed to create order %s %s %s: %s", symbol, side, order_type, e
            )
            return OrderResult(
                order_id="",
                symbol=symbol,
                side=side,
                order_type=order_type,
                price=price or 0.0,
                amount=amount,
                status="failed",
                raw={"error": str(e)},
            )

        # Safe float conversion — CCXT may return None/dict/str for any field
        _fee_obj = result.get("fee") or {}
        _fee_cost = _fee_obj.get("cost") if isinstance(_fee_obj, dict) else None
        order_result = OrderResult(
            order_id=str(result.get("id", "")),
            symbol=symbol,
            side=side,
            order_type=order_type,
            price=_sf(result.get("price")) or _sf(price),
            amount=_sf(result.get("amount")) or _sf(amount),
            status=result.get("status", "open"),
            fee=_sf(_fee_cost),
            timestamp=result.get("datetime", ""),
            raw=result,
        )

        logger.info(
            "Order placed: %s %s %s %.4f @ %.4f | id=%s | status=%s",
            symbol,
            side,
            order_type,
            amount,
            order_result.price,
            order_result.order_id,
            order_result.status,
        )

        return order_result

    async def create_order_with_sl_tp(
        self,
        symbol: str,
        side: str,
        order_type: str,
        amount: float,
        price: Optional[float] = None,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> OrderResult:
        """Place an order with stop-loss and take-profit.

        Exchange-specific SL/TP parameter handling.
        """
        params = {}

        # Exchange-specific SL/TP params
        if self.exchange_id == "binance":
            if stop_loss:
                params["stopLoss"] = {"triggerPrice": stop_loss}
            if take_profit:
                params["takeProfit"] = {"triggerPrice": take_profit}

        elif self.exchange_id == "bybit":
            if stop_loss:
                params["stopLoss"] = str(stop_loss)
            if take_profit:
                params["takeProfit"] = str(take_profit)

        elif self.exchange_id == "bitget":
            if stop_loss:
                params["stopLossPrice"] = stop_loss
            if take_profit:
                params["takeProfitPrice"] = take_profit

        elif self.exchange_id == "okx":
            if stop_loss:
                params["stopLossPrice"] = stop_loss
            if take_profit:
                params["takeProfitPrice"] = take_profit

        else:
            # Generic fallback
            if stop_loss:
                params["stopLoss"] = stop_loss
            if take_profit:
                params["takeProfit"] = take_profit

        return await self.create_order(symbol, side, order_type, amount, price, params)

    async def cancel_order(self, order_id: str, symbol: str) -> bool:
        """Cancel an open order."""
        self._ensure_connected()
        resolved = self._resolve_symbol(symbol)
        try:
            await self.exchange.cancel_order(order_id, resolved)
            logger.info("Order cancelled: %s %s", order_id, symbol)
            return True
        except Exception as e:
            logger.error("Failed to cancel order %s %s: %s", order_id, symbol, e)
            return False

    async def get_open_positions(
        self, symbol: Optional[str] = None, force_fresh: bool = False,
    ) -> list[Position]:
        """Get open futures/swap positions with caching.

        Args:
            force_fresh: If True, bypass cache (use for pre-trade duplicate checks).
        """
        self._ensure_connected()

        # Cache check (only for all-positions call, not symbol-specific, not forced)
        now = time.time()
        if not symbol and not force_fresh:
            cached_time, cached_data = self._positions_cache
            if cached_data is not None and now - cached_time < ACCOUNT_CACHE_TTL:
                return cached_data

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        try:
            if symbol:
                resolved = self._resolve_symbol(symbol)
                positions = await self.exchange.fetch_positions([resolved])
            else:
                positions = await self.exchange.fetch_positions()
        except Exception as e:
            logger.error("Failed to fetch positions: %s", e)
            return []

        result = []
        for pos in positions:
            # Skip positions with zero size
            contracts = _sf(pos.get("contracts"))
            notional = _sf(pos.get("notional"))
            if contracts == 0 and notional == 0:
                continue

            side = pos.get("side", "long")
            entry = _sf(pos.get("entryPrice"))
            amount = contracts if contracts > 0 else abs(notional)

            try:
                lev = int(_sf(pos.get("leverage"), 1))
            except Exception:
                lev = 1

            result.append(
                Position(
                    symbol=pos.get("symbol", ""),
                    side=side,
                    entry_price=entry,
                    amount=amount,
                    unrealized_pnl=_sf(pos.get("unrealizedPnl")),
                    leverage=lev if lev > 0 else 1,
                    liquidation_price=_sf(pos.get("liquidationPrice")),
                    stop_loss=_sf(pos.get("stopLossPrice")) or None,
                    take_profit=_sf(pos.get("takeProfitPrice")) or None,
                    timestamp=pos.get("datetime", ""),
                    raw=pos,
                )
            )

        # Cache all-positions result
        if not symbol:
            self._positions_cache = (time.time(), result)

        logger.debug("Found %d open positions", len(result))
        return result

    async def close_position(
        self, symbol: str, amount_pct: float = 100.0
    ) -> OrderResult:
        """Close an open position (full or partial)."""
        self._ensure_connected()

        resolved = self._resolve_symbol(symbol)

        # Find the position — try resolved and original symbol
        positions = await self.get_open_positions(resolved)
        if not positions:
            positions = await self.get_open_positions(symbol)
        if not positions:
            logger.warning("No open position found for %s", symbol)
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

        params = {"reduceOnly": True}

        return await self.create_order(
            symbol=resolved,
            side=close_side,
            order_type="market",
            amount=close_amount,
            params=params,
        )

    # Bitget-specific "already set" error codes (exact match only)
    _MARGIN_ALREADY_CODES = ("45116", "22002")  # margin mode already set
    _LEVERAGE_ALREADY_CODES = ("45117",)  # leverage already set
    _ALREADY_PHRASES = (
        "not modified",
        "no need to modify",
        "already is the same",
        "margin coin already",
        "leverage already",
    )

    def _is_already_set_error(self, err_str: str, codes: tuple) -> bool:
        """Strict match: only specific Bitget error codes or exact phrases.

        Prevents generic substring matches like "already" from falsely
        suppressing real errors.
        """
        for code in codes:
            if f'"code":"{code}"' in err_str or f"'code':'{code}'" in err_str:
                return True
        low = err_str.lower()
        for phrase in self._ALREADY_PHRASES:
            if phrase in low:
                return True
        return False

    async def set_margin_mode(self, symbol: str, margin_mode: str = "isolated") -> bool:
        """Set margin mode (isolated/cross) for a symbol.

        IMPORTANT: Bitget won't change margin mode if position/order exists on that pair.
        We must verify the current mode, not just accept 'already set' errors — because
        'already set to CROSS' looks the same as 'already set to ISOLATED'.
        """
        self._ensure_connected()
        resolved = self._resolve_symbol(symbol)
        try:
            await self.exchange.set_margin_mode(margin_mode, resolved)
            logger.info("Margin mode set: %s = %s", resolved, margin_mode)
            return True
        except Exception as e:
            err_str = str(e).lower()
            # "Already set" could mean already isolated OR already cross — must verify
            if "already" in err_str or "same" in err_str or "not need" in err_str or "not modified" in err_str:
                # Verify current margin mode from exchange
                try:
                    positions = await self.exchange.fetch_positions([resolved])
                    for p in positions:
                        current_mode = str(p.get("marginMode", "")).lower()
                        if current_mode and current_mode != margin_mode:
                            logger.error(
                                "Margin mode MISMATCH for %s: wanted %s but exchange says %s "
                                "(existing position/order prevents change)",
                                resolved, margin_mode, current_mode,
                            )
                            return False
                except Exception as _ve:
                    logger.warning("Could not verify margin mode for %s: %s", resolved, _ve)
                logger.info("Margin mode already %s for %s", margin_mode, resolved)
                return True
            logger.error("Failed to set margin mode %s %s: %s", resolved, margin_mode, e)
            return False

    async def set_leverage(self, symbol: str, leverage: int) -> bool:
        """Set leverage for a symbol."""
        self._ensure_connected()
        resolved = self._resolve_symbol(symbol)
        try:
            await self.exchange.set_leverage(leverage, resolved)
            logger.info("Leverage set: %s = %dx", resolved, leverage)
            return True
        except Exception as e:
            if self._is_already_set_error(str(e), self._LEVERAGE_ALREADY_CODES):
                logger.info("Leverage already %dx for %s", leverage, resolved)
                return True
            logger.error("Failed to set leverage %s %dx: %s", resolved, leverage, e)
            return False

    async def get_ticker(self, symbol: str) -> Ticker:
        """Get current ticker data."""
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                ticker = await self.exchange.fetch_ticker(resolved)
                break
            except (
                ccxt.NetworkError,
                ccxt.ExchangeNotAvailable,
                ccxt.RequestTimeout,
            ) as e:
                if attempt < max_retries:
                    wait = 2 ** attempt
                    logger.warning(
                        "Transient error fetching ticker %s (attempt %d/%d), retrying in %ds: %s",
                        symbol, attempt, max_retries, wait, type(e).__name__,
                    )
                    await asyncio.sleep(wait)
                    if self._rate_limiter:
                        await self._rate_limiter.acquire()
                else:
                    logger.error("Failed to fetch ticker %s after %d attempts: %s", symbol, max_retries, e)
                    raise
            except Exception as e:
                logger.error("Failed to fetch ticker %s: %s", symbol, e)
                raise

        return Ticker(
            symbol=symbol,
            last=_sf(ticker.get("last")),
            bid=_sf(ticker.get("bid")),
            ask=_sf(ticker.get("ask")),
            high=_sf(ticker.get("high")),
            low=_sf(ticker.get("low")),
            volume=_sf(ticker.get("baseVolume")),
            timestamp=ticker.get("datetime", ""),
        )

    # ── Derivatives data (crypto only) ────────────────────────────

    async def get_funding_rate(self, symbol: str) -> dict:
        """Get current funding rate via ccxt fetchFundingRate."""
        self._ensure_connected()

        cache_key = symbol
        now = time.time()
        if cache_key in self._funding_cache:
            cached_time, cached_data = self._funding_cache[cache_key]
            if now - cached_time < FUNDING_CACHE_TTL:
                return cached_data

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)
        try:
            result = await self.exchange.fetch_funding_rate(resolved)
        except Exception as e:
            logger.debug("Failed to fetch funding rate %s: %s", symbol, e)
            raise

        data = {
            "symbol": symbol,
            "funding_rate": _sf(result.get("fundingRate")),
            "funding_timestamp": result.get("fundingDatetime", ""),
            "estimated_rate": _sf(result.get("fundingRate")),
        }

        self._funding_cache[cache_key] = (now, data)
        return data

    async def get_funding_rate_history(
        self, symbol: str, limit: int = 100
    ) -> pd.DataFrame:
        """Get historical funding rates via ccxt fetchFundingRateHistory."""
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)
        try:
            history = await self.exchange.fetch_funding_rate_history(
                resolved, limit=limit
            )
        except Exception as e:
            logger.debug("Failed to fetch funding history %s: %s", symbol, e)
            raise

        if not history:
            return pd.DataFrame(columns=["funding_rate"])

        rows = []
        for item in history:
            ts = item.get("timestamp", 0)
            rate = _sf(item.get("fundingRate"))
            rows.append({"timestamp": ts, "funding_rate": rate})

        df = pd.DataFrame(rows)
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)
        return df

    async def get_open_interest_history(
        self, symbol: str, timeframe: str = "1h", limit: int = 100
    ) -> pd.DataFrame:
        """Get historical open interest via ccxt fetchOpenInterestHistory."""
        self._ensure_connected()

        cache_key = f"{symbol}:{timeframe}:{limit}"
        now = time.time()
        if cache_key in self._oi_cache:
            cached_time, cached_df = self._oi_cache[cache_key]
            if now - cached_time < OI_CACHE_TTL:
                return cached_df.copy()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)
        tf = TIMEFRAME_MAP.get(timeframe, timeframe)
        try:
            history = await self.exchange.fetch_open_interest_history(
                resolved, tf, limit=limit
            )
        except Exception as e:
            logger.debug("Failed to fetch OI history %s: %s", symbol, e)
            raise

        if not history:
            return pd.DataFrame(columns=["open_interest"])

        rows = []
        for item in history:
            oi = float(
                item.get("openInterestAmount", 0)
                or item.get("openInterestValue", 0)
                or 0
            )
            rows.append({"timestamp": item.get("timestamp", 0), "open_interest": oi})

        df = pd.DataFrame(rows)
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)

        self._oi_cache[cache_key] = (now, df)
        return df

    # ── Pre-flight checks ──────────────────────────────────────────

    async def preflight_check(
        self,
        symbol: str,
        amount: float,
        leverage: int,
        notional: float,
    ) -> tuple[bool, str]:
        """Validate a trade BEFORE placing the order.

        Returns (ok, reason). ok=False means don't trade.
        Checks: market active, min amount, min notional, leverage tier,
        free balance sufficient.
        """
        self._ensure_connected()
        try:
            resolved = self._resolve_symbol(symbol)

            # 1. Market must exist and be active
            if resolved not in self.exchange.markets:
                return False, f"market not found: {resolved}"
            mkt = self.exchange.markets[resolved]
            if not mkt.get("active", True):
                return False, f"market inactive: {resolved}"
            if not (mkt.get("swap", False) or mkt.get("type") == "swap"):
                return False, f"not a swap market: {resolved}"

            # 2. Min amount and min notional
            limits = mkt.get("limits", {}) or {}
            amount_min = (limits.get("amount", {}) or {}).get("min")
            if amount_min and amount < amount_min:
                return False, f"amount {amount} < min {amount_min}"
            cost_min = (limits.get("cost", {}) or {}).get("min")
            if cost_min and notional < cost_min:
                return False, f"notional {notional:.2f} < min {cost_min}"

            # 3. Leverage tier check (Bitget specific)
            max_lev = None
            try:
                info = mkt.get("info", {}) or {}
                # Bitget returns maxLever as string in market info
                for key in ("maxLever", "maxLeverage", "max_leverage"):
                    if key in info:
                        max_lev = float(info[key])
                        break
                if max_lev is None:
                    # Fallback to ccxt generic
                    lev_limits = (limits.get("leverage", {}) or {}).get("max")
                    if lev_limits:
                        max_lev = float(lev_limits)
            except Exception:
                pass

            if max_lev and leverage > max_lev:
                return False, f"leverage {leverage}x > max {max_lev}x for {resolved}"

            # 4. Free balance check (required margin + 20% buffer for fees)
            try:
                balance = await self.get_balance()
                free_usdt = _sf(balance.get("free"))
                required = notional / leverage * 1.2  # 20% safety buffer
                if free_usdt < required:
                    return False, f"insufficient free balance: ${free_usdt:.2f} < ${required:.2f} required"
            except Exception as e:
                logger.warning("Preflight balance check failed for %s: %s", symbol, e)
                # Don't block on balance fetch failure — exchange will reject if truly insufficient

            return True, "ok"
        except Exception as e:
            logger.error("Preflight check exception for %s: %s", symbol, e)
            return False, f"preflight exception: {e}"

    # ── Plan orders (TP/SL as separate trigger orders) ─────────────

    async def create_plan_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        trigger_price: float,
        plan_type: str = "loss_plan",
        trigger_type: str = "mark_price",
        execute_price: Optional[float] = None,
    ) -> OrderResult:
        """Place a partial TP/SL plan order via triggerPrice routing.

        Uses triggerPrice (not stopLossPrice/takeProfitPrice) so Bitget
        routes to place-plan-order which respects the amount parameter
        for partial close (1/3 TP1, 2/3 TP2).

        Args:
            symbol: Trading pair (e.g., 'SOL/USDT')
            side: 'buy' or 'sell' (close side)
            amount: Order size in coins (partial OK)
            trigger_price: Trigger price for the plan order
            plan_type: 'loss_plan' (SL) or 'profit_plan' (TP)
            trigger_type: 'mark_price' or 'last_price'

        Returns:
            OrderResult with plan order ID.
        """
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)

        # Round trigger_price to market price precision (Bitget rejects extra
        # decimals with error 40808 — e.g., 0.9747342857142857 for SUI with
        # priceScale=4). Must be done BEFORE building params so every plan
        # order (initial SL/TP, BE SL, TP2) gets the correct tick-size.
        try:
            trigger_price = float(self.exchange.price_to_precision(resolved, trigger_price))
        except Exception as _pe:
            logger.warning("price_to_precision failed for %s trigger=%s: %s", resolved, trigger_price, _pe)

        # For PARTIAL TP/SL, we must use triggerPrice (not stopLossPrice/takeProfitPrice).
        # CCXT Bitget routing:
        #   stopLossPrice/takeProfitPrice → place-pos-tpsl (FULL position, ignores amount)
        #   triggerPrice → place-plan-order (respects amount, allows partial close)
        params = {
            "triggerPrice": trigger_price,
            "triggerType": trigger_type,
            "reduceOnly": True,
        }
        # NOTE: DO NOT set executePrice="0" — Bitget v2 rejects with error 43011
        # ("executePrice <= 0"). For market execution on trigger, simply omit the
        # field and pass type="market" — CCXT handles this correctly.
        #
        # Stop-LIMIT mode: if execute_price provided, plan order becomes a
        # trigger-limit (Bitget executes as a limit at execute_price when trigger
        # fires, instead of market). Avoids SL slippage on fast moves.
        order_type = "market"
        order_price = None
        if execute_price is not None:
            try:
                execute_price = float(self.exchange.price_to_precision(resolved, execute_price))
            except Exception as _pe:
                logger.warning("price_to_precision failed for %s execute_price=%s: %s", resolved, execute_price, _pe)
            params["executePrice"] = execute_price
            order_type = "limit"
            order_price = execute_price

        # Match entry margin mode (isolated) so plan order attaches to the
        # isolated position correctly. CCXT forces marginMode on trigger path.
        if self.exchange_id == "bitget":
            params.setdefault("marginMode", "isolated")

        # Hedge mode: plan orders are always reduce-only TP/SL closing the
        # position, so reduceOnly is True here.
        for k, v in self._hedge_params(side, reduce_only=True).items():
            params.setdefault(k, v)

        try:
            result = await self.exchange.create_order(
                symbol=resolved,
                type=order_type,
                side=side,
                amount=amount,
                price=order_price,
                params=params,
            )
        except Exception as e:
            logger.error(
                "Failed to create plan order %s %s %s @ %.4f: %s (%s)",
                symbol, plan_type, side, trigger_price, e, type(e).__name__,
            )
            return OrderResult(
                order_id="",
                symbol=symbol,
                side=side,
                order_type=f"plan_{plan_type}",
                price=trigger_price,
                amount=amount,
                status="failed",
                raw={"error": str(e), "error_type": type(e).__name__},
            )

        order_id = str(result.get("id", ""))
        logger.info(
            "Plan order placed: %s %s %s %.4f @ %.4f | id=%s",
            symbol, plan_type, side, amount, trigger_price, order_id,
        )

        return OrderResult(
            order_id=order_id,
            symbol=symbol,
            side=side,
            order_type=f"plan_{plan_type}",
            price=trigger_price,
            amount=amount,
            status=result.get("status", "open"),
            raw=result,
        )

    async def create_position_sl(
        self,
        symbol: str,
        side: str,
        trigger_price: float,
        trigger_type: str = "mark_price",
        execute_price: Optional[float] = None,
    ) -> OrderResult:
        """Place a POSITION-LEVEL SL (planType=pos_loss) — attached to position.

        Unlike create_plan_order (loss_plan), pos_loss does NOT consume a
        reduceOnly order slot. This avoids Bitget's "position is insufficient"
        error when a limit reduceOnly TP (e.g. TP2) already occupies the slot.

        On trigger → closes ENTIRE remaining position at market.

        Args:
            symbol: Trading pair (e.g. 'SOL/USDT')
            side: Close side — 'sell' for long position, 'buy' for short
            trigger_price: SL trigger price
            trigger_type: 'mark_price' or 'fill_price'
        """
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)

        try:
            trigger_price = float(self.exchange.price_to_precision(resolved, trigger_price))
        except Exception as _pe:
            logger.warning("price_to_precision failed for %s trigger=%s: %s", resolved, trigger_price, _pe)

        # holdSide differs by mode:
        #   one-way: holdSide is OPEN direction (buy/sell). close-long(sell)→'buy'
        #   hedge:   holdSide is POSITION side (long/short). close-long(sell)→'long'
        if self._bitget_hedge_mode:
            hold_side = "long" if side == "sell" else "short"
        else:
            hold_side = "buy" if side == "sell" else "sell"

        try:
            market = self.exchange.market(resolved)
            req = {
                "symbol": market["id"],
                "productType": "USDT-FUTURES",
                "marginMode": "isolated",
                "marginCoin": "USDT",
                "planType": "pos_loss",
                "triggerPrice": self.exchange.price_to_precision(resolved, trigger_price),
                "triggerType": trigger_type,
                "holdSide": hold_side,
            }
            # Stop-LIMIT: when execute_price set, trigger fires → limit at executePrice
            # (instead of market). Avoids slippage on BE SL fast moves.
            if execute_price is not None:
                req["executePrice"] = self.exchange.price_to_precision(resolved, execute_price)
            response = await self.exchange.privateMixPostV2MixOrderPlaceTpslOrder(req)
        except Exception as e:
            logger.error(
                "Failed to create pos_loss SL %s %s @ %.4f: %s (%s)",
                symbol, side, trigger_price, e, type(e).__name__,
            )
            return OrderResult(
                order_id="",
                symbol=symbol,
                side=side,
                order_type="pos_loss",
                price=trigger_price,
                amount=0.0,
                status="failed",
                raw={"error": str(e), "error_type": type(e).__name__},
            )

        # Bitget returns {code, msg, data: {orderId, clientOid}}
        data = response.get("data", {}) if isinstance(response, dict) else {}
        order_id = str(data.get("orderId", "") or data.get("orderID", ""))

        logger.info(
            "Position SL (pos_loss) placed: %s %s @ %.4f holdSide=%s | id=%s",
            symbol, side, trigger_price, hold_side, order_id,
        )

        return OrderResult(
            order_id=order_id,
            symbol=symbol,
            side=side,
            order_type="pos_loss",
            price=trigger_price,
            amount=0.0,
            status="open" if order_id else "failed",
            raw=response if isinstance(response, dict) else {"response": response},
        )

    async def create_limit_reduce_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        post_only: bool = True,
    ) -> OrderResult:
        """Place a resting limit reduceOnly order (maker TP).

        Used for TP1/TP2 to save fees: maker %0.02 vs taker %0.06 on plan orders.
        - LONG TP: side='sell', price above current → sits in asks as maker
        - SHORT TP: side='buy', price below current → sits in bids as maker
        - postOnly=True: exchange rejects if would cross spread (guarantees maker)
        - reduceOnly=True: cannot open reverse position
        """
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)

        # Round to tick-size precision (avoid Bitget 40808)
        try:
            price = float(self.exchange.price_to_precision(resolved, price))
        except Exception as _pe:
            logger.warning("price_to_precision failed for %s price=%s: %s", resolved, price, _pe)

        # Hedge mode workaround: Bitget rejects regular limit reduce-only orders
        # in hedge mode with code 22002 ("No position to close"). f0c04d8
        # routed through create_plan_order (CCXT create_order + triggerPrice)
        # but THAT path lands on Bitget's placeOrder endpoint with stopPrice,
        # not placeTpslOrder — so when the trigger fires, the resulting close
        # hits the same broken reduceOnly path and Bitget shows the order as
        # cancelled/failed (APT 2026-05-01: TP1 plan never filled, user had
        # to manually capture profit). Direct call to placeTpslOrder with
        # planType=profit_plan + amount param is the canonical partial-TP
        # path in hedge mode.
        if self.exchange_id == "bitget" and self._bitget_hedge_mode:
            try:
                amount_str = self.exchange.amount_to_precision(resolved, amount)
            except Exception:
                amount_str = str(amount)
            try:
                price_str = self.exchange.price_to_precision(resolved, price)
            except Exception:
                price_str = str(price)
            # holdSide for hedge close: side=sell→long pos, side=buy→short pos
            hold_side = "long" if side == "sell" else "short"
            # executePrice = triggerPrice → places LIMIT order at trigger price
            # when triggered, instead of market. Result: maker fee (~0.02%) most
            # of the time vs taker (~0.06%) for market trigger. APT 2026-05-01:
            # round-trip taker fees ate %66 of $5.5 profit — limit fill saves
            # ~%0.04 round trip. Risk: if mark touches trigger and immediately
            # retraces, limit may not fill (TP miss). Acceptable: TP1 momentum
            # trades rarely retrace within seconds of crossing 0.8R.
            try:
                market = self.exchange.market(resolved)
                req = {
                    "symbol": market["id"],
                    "productType": "USDT-FUTURES",
                    "marginMode": "isolated",
                    "marginCoin": "USDT",
                    "planType": "profit_plan",
                    "triggerPrice": price_str,
                    "triggerType": "mark_price",
                    "holdSide": hold_side,
                    "size": amount_str,           # partial close size
                    "executePrice": price_str,    # limit-on-trigger (maker)
                }
                response = await self.exchange.privateMixPostV2MixOrderPlaceTpslOrder(req)
            except Exception as e:
                logger.error(
                    "Failed to create partial TP (profit_plan) %s %s %.6f @ %s: %s (%s)",
                    symbol, side, amount, price_str, e, type(e).__name__,
                )
                return OrderResult(
                    order_id="",
                    symbol=symbol,
                    side=side,
                    order_type="limit_reduce",
                    price=price,
                    amount=amount,
                    status="failed",
                    raw={"error": str(e), "error_type": type(e).__name__, "_is_plan_order": True, "_plan_type": "profit_plan"},
                )
            data = response.get("data", {}) if isinstance(response, dict) else {}
            order_id = str(data.get("orderId", "") or data.get("orderID", ""))
            logger.info(
                "Partial TP (profit_plan, limit-on-trigger) placed: %s %s %.6f @ %s holdSide=%s | id=%s",
                symbol, side, amount, price_str, hold_side, order_id,
            )
            return OrderResult(
                order_id=order_id,
                symbol=symbol,
                side=side,
                order_type="limit_reduce",
                price=price,
                amount=amount,
                status="open" if order_id else "failed",
                raw={"_is_plan_order": True, "_plan_type": "profit_plan", **(response if isinstance(response, dict) else {"response": response})},
            )

        params: dict = {
            "reduceOnly": True,
        }
        if post_only:
            params["postOnly"] = True
        if self.exchange_id == "bitget":
            params.setdefault("marginMode", "isolated")

        try:
            result = await self.exchange.create_order(
                symbol=resolved,
                type="limit",
                side=side,
                amount=amount,
                price=price,
                params=params,
            )
        except Exception as e:
            logger.error(
                "Failed to create limit reduce order %s %s %.6f @ %.6f: %s (%s)",
                symbol, side, amount, price, e, type(e).__name__,
            )
            return OrderResult(
                order_id="",
                symbol=symbol,
                side=side,
                order_type="limit_reduce",
                price=price,
                amount=amount,
                status="failed",
                raw={"error": str(e), "error_type": type(e).__name__},
            )

        order_id = str(result.get("id", ""))
        logger.info(
            "Limit reduce order placed: %s %s %.6f @ %.6f | id=%s",
            symbol, side, amount, price, order_id,
        )

        return OrderResult(
            order_id=order_id,
            symbol=symbol,
            side=side,
            order_type="limit_reduce",
            price=price,
            amount=amount,
            status=result.get("status", "open"),
            raw=result,
        )

    async def cancel_limit_reduce_order(self, order_id: str, symbol: str) -> bool:
        """Cancel a TP order placed via create_limit_reduce_order.

        In hedge mode this is actually a profit_plan (placeTpslOrder), so we
        cancel via the plan-order endpoint. In one-way mode it's a real limit
        reduce-only on the regular order book.
        """
        self._ensure_connected()
        if self._rate_limiter:
            await self._rate_limiter.acquire()
        resolved = self._resolve_symbol(symbol)
        # Hedge mode: route to plan cancel
        if self.exchange_id == "bitget" and self._bitget_hedge_mode:
            return await self.cancel_plan_order(order_id, symbol, plan_type="profit_plan")
        try:
            await self.exchange.cancel_order(order_id, resolved)
            logger.info("Limit reduce order cancelled: %s %s", order_id, symbol)
            return True
        except Exception as e:
            logger.warning("cancel_limit_reduce_order failed for %s: %s", order_id, e)
            return False

    async def cancel_plan_order(self, order_id: str, symbol: str, plan_type: str = "loss_plan") -> bool:
        """Cancel a plan/trigger order (TP/SL).

        Bitget plan orders span 4 planTypes (loss_plan, profit_plan, pos_loss,
        pos_profit) and CCXT's unified cancel_order silently raises IndexError
        when its response-parsing assumes the wrong type — APT 2026-05-01:
        TP1 cancel via `stop=True` and `planType=pos_profit` both raised "list
        index out of range", leaving the order live as orphan. When the trigger
        later fired, Bitget rejected with "No positions to close".

        Strategy:
        1. Try CCXT's stop=True (works for most triggerPrice plans)
        2. Fallback to direct V2 cancel-plan-order with each planType, hitting
           the canonical Bitget endpoint instead of relying on CCXT's routing.
        """
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)

        def _is_already_gone(err_str: str) -> bool:
            s = err_str.lower()
            return any(t in s for t in ("not exist", "already", "filled", "doesn't exist", "no record"))

        errors: list[str] = []

        # 1) CCXT unified cancel with stop=True
        try:
            await self.exchange.cancel_order(order_id, resolved, params={"stop": True})
            logger.info("Plan order cancelled (trigger): %s %s", order_id, symbol)
            return True
        except Exception as e1:
            if _is_already_gone(str(e1)):
                logger.info("Plan order %s already gone: %s", order_id, e1)
                return True
            errors.append(f"stop=True: {e1}")

        # 2) Direct V2 cancel-plan-order — tries the canonical Bitget endpoint
        # with explicit planType. Cycle through all 4 types because CCXT's
        # unified routing can mismap (verified APT 2026-05-01: list index
        # out of range for both stop=True and planType fallback).
        try:
            market = self.exchange.market(resolved)
            bitget_id = market["id"]
        except Exception:
            bitget_id = None
        if bitget_id and self.exchange_id == "bitget":
            # Order matters: most likely planType for the caller's plan_type first
            primary = "pos_loss" if plan_type == "loss_plan" else ("pos_profit" if plan_type == "profit_plan" else plan_type)
            secondary = "loss_plan" if plan_type == "loss_plan" else "profit_plan"
            tried = []
            for pt in (primary, secondary, "pos_loss", "pos_profit", "loss_plan", "profit_plan"):
                if pt in tried:
                    continue
                tried.append(pt)
                try:
                    resp = await self.exchange.privateMixPostV2MixOrderCancelPlanOrder({
                        "symbol": bitget_id,
                        "productType": "USDT-FUTURES",
                        "marginCoin": "USDT",
                        "planType": pt,
                        "orderId": str(order_id),
                    })
                    code = resp.get("code") if isinstance(resp, dict) else None
                    if code == "00000":
                        logger.info("Plan order cancelled (V2 direct planType=%s): %s %s", pt, order_id, symbol)
                        return True
                    msg = (resp.get("msg") or "").lower() if isinstance(resp, dict) else ""
                    if _is_already_gone(msg):
                        logger.info("Plan order %s already gone (V2 planType=%s): %s", order_id, pt, msg)
                        return True
                    errors.append(f"V2 planType={pt}: code={code} msg={msg}")
                except Exception as ex:
                    if _is_already_gone(str(ex)):
                        logger.info("Plan order %s already gone (V2 planType=%s): %s", order_id, pt, ex)
                        return True
                    errors.append(f"V2 planType={pt}: {ex}")

        logger.error("Failed to cancel plan order %s %s — all paths errored: %s", order_id, symbol, " | ".join(errors))
        return False

    async def get_plan_orders(self, symbol: str) -> Optional[list[dict]]:
        """Fetch open trigger/plan orders for a symbol.

        Fetches ALL trigger-based orders — covers both:
          - Trigger tab: triggerPrice plan orders (loss_plan, profit_plan)
          - TP/SL tab: position-level TPSL (pos_loss, pos_profit)

        Bitget's `stop=True` only returns the Trigger tab list; pos-level
        TPSL needs a separate `planType=pos_*` query. Without merging
        both, the defensive SL check loops "missing → re-place" every
        cycle for newly placed pos_loss orders (ADA 2026-05-01 incident).

        Returns None on error so caller can distinguish from empty list.
        """
        self._ensure_connected()

        if self._rate_limiter:
            await self._rate_limiter.acquire()

        resolved = self._resolve_symbol(symbol)
        merged: list[dict] = []
        seen_ids: set[str] = set()

        def _absorb(orders):
            if not orders:
                return
            for o in orders:
                oid = str(o.get("id", "") or (o.get("info", {}) or {}).get("orderId", "") or (o.get("info", {}) or {}).get("planOrderId", ""))
                if oid and oid not in seen_ids:
                    seen_ids.add(oid)
                    merged.append(o)

        any_success = False
        # 1) Trigger tab — loss_plan / profit_plan (triggerPrice-based)
        try:
            orders = await self.exchange.fetch_open_orders(
                resolved, params={"stop": True}
            )
            _absorb(orders)
            any_success = True
        except Exception as e:
            logger.warning("get_plan_orders: stop=True fetch failed for %s: %s", symbol, e)

        # 2) TP/SL tab — pos_loss / pos_profit (position-level)
        # CCXT's fetch_open_orders doesn't reliably route planType=pos_loss
        # to the right Bitget V2 endpoint (returns empty silently — ADA
        # 2026-05-01 spam: defensive re-fired every 2 min after cooldown
        # because pos_loss never showed up in the merged list). Call the
        # raw V2 endpoint directly.
        try:
            market = self.exchange.market(resolved)
            bitget_id = market["id"]  # e.g. ADAUSDT
        except Exception:
            bitget_id = None
        # Note: pos_loss / pos_profit SL/TP are NOT in orders-plan-pending —
        # Bitget V2 returns 40812 "The condition planType is not met" for
        # those planTypes (verified ADA 2026-05-01 forensic). Position-level
        # TPSL state lives inline on the position object as
        # raw.info.stopLoss / stopLossId / stopSurplus / stopSurplusId, which
        # the defensive SL check in position_manager reads directly. So we
        # don't bother fetching pos-level TPSL here.

        if any_success:
            return merged
        logger.error("Failed to fetch plan orders %s — all paths errored", symbol)
        return None  # None = unknown state, caller should NOT assume filled

    # ── Health ─────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        """Check exchange connectivity."""
        try:
            self._ensure_connected()
            await self.exchange.fetch_time()
            return True
        except Exception:
            return False
