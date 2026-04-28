"""
Pair Fetcher — auto-fetch top USDT swap pairs from Bitget by daily volume.

Runs at startup and every 6 hours, updates pairs.json and notifies via Telegram.
"""

import asyncio
import json
import os
from datetime import datetime
from typing import Optional

from core.utils import get_logger, load_json_config

logger = get_logger(__name__)

DEFAULT_FILTER = {
    "auto_fetch": True,
    "min_daily_volume_usdt": 10_000_000,
    "max_pairs": 100,
    "blacklist": [],
    "always_include": ["BTC/USDT", "ETH/USDT", "SOL/USDT"],
}

# Bases that are NOT crypto — stocks, commodities, indices.
# These get categorised as "stocks" market_type so BTC correlation is skipped.
NON_CRYPTO_BASES = {
    # Stocks / equities
    "TSLA", "MSTR", "NVDA", "PLTR", "AAPL", "AMZN", "GOOGL", "META",
    "COIN", "GME", "MSFT", "HOOD", "RDDT", "AVGO", "ARM", "ASML",
    "IBM", "INTC", "MU", "CSCO", "ORCL", "BABA", "JD", "FUTU",
    "LLY", "UNH", "PEP", "MCD", "COST", "WMT", "MA", "GE", "F",
    # ETFs / Indices
    "SPX", "QQQ", "SPY",
    # Commodities & precious metals
    "XAUT", "PAXG", "XAU", "XAG", "XPD", "XPT",
}


class PairFetcher:
    """Fetches and filters top pairs from exchange by volume."""

    def __init__(
        self,
        exchange=None,
        config: Optional[dict] = None,
        pairs_path: str = "config/pairs.json",
    ):
        self.exchange = exchange
        self.config = config or {}
        self.pairs_path = pairs_path
        self._running = False
        self._last_fetch: Optional[datetime] = None
        self.whitelist: set[str] = set()  # Exposed for scanner to check

    def _get_filter_config(self) -> dict:
        """Get pair filter configuration with defaults.

        Supports PAIR_WHITELIST env var (comma-separated):
            PAIR_WHITELIST=BTC/USDT,ETH/USDT,SOL/USDT
        """
        cfg = {**DEFAULT_FILTER, **self.config.get("pair_filter", {})}
        # Env var override for whitelist (Railway-friendly)
        env_wl = os.environ.get("PAIR_WHITELIST", "")
        if env_wl:
            cfg["whitelist"] = [p.strip() for p in env_wl.split(",") if p.strip()]
        return cfg

    async def fetch_top_pairs(self) -> list[str]:
        """Fetch top USDT swap pairs from exchange sorted by 24h volume.

        Returns:
            List of pair symbols (e.g., ['BTC/USDT', 'ETH/USDT', ...])
        """
        if not self.exchange or not self.exchange.exchange:
            logger.error("Exchange not connected for pair fetching")
            return []

        filter_cfg = self._get_filter_config()
        min_volume = filter_cfg.get("min_daily_volume_usdt", 10_000_000)
        max_pairs = filter_cfg.get("max_pairs", 40)
        blacklist = set(filter_cfg.get("blacklist", []))
        always_include = filter_cfg.get("always_include", [])
        whitelist = set(filter_cfg.get("whitelist", []))
        self.whitelist = whitelist  # Store for scanner access
        if whitelist:
            logger.info("Whitelist active: %d pairs (WL-only mode — non-WL pairs skipped)", len(whitelist))

        try:
            # Fetch all tickers (includes 24h volume)
            tickers = await self.exchange.exchange.fetch_tickers()
        except Exception as e:
            logger.error("Failed to fetch tickers: %s", e)
            return []

        # ── WL-ONLY MODE ──
        # Whitelist set'liyse: SADECE WL pair'lerini scope'a al, non-WL'i hiç tarama.
        # Volume/blacklist/max_pairs filtreleri WL'de bypass — direkt validate edip dön.
        # Karar: 2026-04-28 (disp_ob retire + WL-only mode commit'i)
        if whitelist:
            valid_swap_symbols_wl = set()
            for sym, market_info in self.exchange.exchange.markets.items():
                if market_info.get("swap", False) or market_info.get("type") == "swap":
                    valid_swap_symbols_wl.add(sym)
                    base_sym = sym.split(":")[0] if ":" in sym else sym
                    valid_swap_symbols_wl.add(base_sym)

            wl_top_crypto = []
            wl_stocks = []
            wl_removed = 0
            for pair in whitelist:
                base = pair.split("/")[0]
                # Resolve symbol for swap-only markets (e.g. XAU/USDT → XAU/USDT:USDT)
                resolved = pair
                if pair not in self.exchange.exchange.markets:
                    quote = pair.split("/")[1] if "/" in pair else "USDT"
                    swap_sym = f"{pair}:{quote}"
                    if swap_sym in self.exchange.exchange.markets:
                        resolved = swap_sym
                try:
                    t = await self.exchange.exchange.fetch_ticker(resolved)
                    if t and t.get("last"):
                        if base in NON_CRYPTO_BASES:
                            wl_stocks.append(pair)
                        else:
                            wl_top_crypto.append(pair)
                    else:
                        wl_removed += 1
                        logger.warning("WL pair has no ticker, removing: %s", pair)
                except Exception:
                    wl_removed += 1
                    logger.warning("WL pair ticker validation failed, removing: %s", pair)

            self._last_fetch = datetime.utcnow()
            logger.info(
                "WL-only fetch: %d crypto + %d stocks (from %d WL pairs, %d removed)",
                len(wl_top_crypto), len(wl_stocks), len(whitelist), wl_removed,
            )
            return wl_top_crypto, wl_stocks

        # Build set of valid swap market symbols for fast lookup
        valid_swap_symbols = set()
        for sym, market_info in self.exchange.exchange.markets.items():
            if market_info.get("swap", False) or market_info.get("type") == "swap":
                # Store both formats: "BTC/USDT:USDT" and "BTC/USDT"
                valid_swap_symbols.add(sym)
                base_sym = sym.split(":")[0] if ":" in sym else sym
                valid_swap_symbols.add(base_sym)

        # Filter: USDT swap pairs with sufficient volume
        pairs_with_volume = []
        for symbol, ticker in tickers.items():
            # Only USDT pairs
            if not symbol.endswith("/USDT") and not symbol.endswith("/USDT:USDT"):
                continue

            # Normalize symbol
            clean_symbol = symbol.split(":")[0] if ":" in symbol else symbol

            # Must exist as a swap market on the exchange
            if clean_symbol not in valid_swap_symbols and symbol not in valid_swap_symbols:
                continue

            # Skip blacklisted
            if clean_symbol in blacklist:
                continue

            # Skip stablecoins (not tradeable assets)
            base = clean_symbol.split("/")[0]
            skip_bases = {
                "USDC", "BUSD", "DAI", "TUSD", "FDUSD", "USDD", "USDP",
            }
            if base in skip_bases:
                continue
            # Skip leveraged tokens (3L, 3S, UP, DOWN, etc.)
            if any(base.endswith(s) for s in ("3L", "3S", "5L", "5S", "UP", "DOWN", "BULL", "BEAR")):
                continue

            # Volume filter — always apply minimum volume
            quote_vol = ticker.get("quoteVolume") or 0
            if quote_vol < min_volume:
                # Still include if whitelisted (curated pairs bypass volume)
                if not whitelist or clean_symbol not in whitelist:
                    continue

            pairs_with_volume.append((clean_symbol, quote_vol, base))

        # Sort by volume descending
        pairs_with_volume.sort(key=lambda x: x[1], reverse=True)

        # Take top N and categorise
        top_pairs = []
        stock_pairs = []
        for symbol, _vol, base in pairs_with_volume[:max_pairs]:
            if base in NON_CRYPTO_BASES:
                stock_pairs.append(symbol)
            else:
                top_pairs.append(symbol)

        # Ensure always_include pairs are present
        for pair in always_include:
            if pair not in top_pairs:
                top_pairs.append(pair)

        # Validate tickers — remove pairs whose ticker/swap symbol doesn't work
        all_to_validate = top_pairs + stock_pairs
        validated_crypto = []
        validated_stocks = []
        removed = 0
        for pair in all_to_validate:
            try:
                # Resolve symbol for swap-only markets (e.g. XAU/USDT → XAU/USDT:USDT)
                resolved = pair
                if pair not in self.exchange.exchange.markets:
                    quote = pair.split("/")[1] if "/" in pair else "USDT"
                    swap_sym = f"{pair}:{quote}"
                    if swap_sym in self.exchange.exchange.markets:
                        resolved = swap_sym

                t = await self.exchange.exchange.fetch_ticker(resolved)
                if t and t.get("last"):
                    base = pair.split("/")[0]
                    if base in NON_CRYPTO_BASES:
                        validated_stocks.append(pair)
                    else:
                        validated_crypto.append(pair)
                else:
                    removed += 1
            except Exception:
                logger.warning("Ticker validation failed, removing: %s", pair)
                removed += 1
        top_pairs = validated_crypto
        stock_pairs = validated_stocks

        self._last_fetch = datetime.utcnow()

        logger.info(
            "Fetched %d crypto + %d stocks pairs (from %d tickers, min_vol=%s, max=%d, %d removed)",
            len(top_pairs),
            len(stock_pairs),
            len(tickers),
            f"${min_volume:,.0f}",
            max_pairs,
            removed,
        )

        return top_pairs, stock_pairs

    def update_pairs_config(self, pairs: list[str], stock_pairs: list[str] | None = None) -> None:
        """Write fetched pairs to pairs.json."""
        try:
            pairs_config = load_json_config(self.pairs_path)
        except Exception:
            pairs_config = {}

        # Keep forex pairs unchanged
        forex_pairs = pairs_config.get("forex", [])

        pairs_config["crypto"] = pairs
        pairs_config["stocks"] = stock_pairs or []
        pairs_config["forex"] = forex_pairs

        try:
            os.makedirs(os.path.dirname(self.pairs_path) or ".", exist_ok=True)
            with open(self.pairs_path, "w", encoding="utf-8") as f:
                json.dump(pairs_config, f, indent=2)

            logger.info("Pairs config updated: %d crypto + %d stocks", len(pairs), len(stock_pairs or []))
        except IOError as e:
            logger.error("Failed to save pairs config: %s", e)

    async def fetch_and_update(self) -> list[str]:
        """Fetch top pairs and update config. Returns the crypto pair list."""
        result = await self.fetch_top_pairs()
        crypto_pairs, stock_pairs = result if isinstance(result, tuple) else (result, [])

        if crypto_pairs or stock_pairs:
            self.update_pairs_config(crypto_pairs, stock_pairs)

        return crypto_pairs

    async def auto_fetch_loop(self, interval_hours: float = 6.0) -> None:
        """Periodic loop: fetch and update pairs every N hours.

        Args:
            interval_hours: How often to refresh pairs (default: 6 hours)
        """
        self._running = True
        interval_seconds = interval_hours * 3600

        logger.info("Pair auto-fetch loop started (interval=%.0fh)", interval_hours)

        while self._running:
            await asyncio.sleep(interval_seconds)

            if not self._running:
                break

            try:
                pairs = await self.fetch_and_update()
                logger.info("Auto-fetch complete: %d pairs updated", len(pairs))
            except Exception as e:
                logger.error("Auto-fetch failed: %s", e)

    def stop(self) -> None:
        """Stop the auto-fetch loop."""
        self._running = False
