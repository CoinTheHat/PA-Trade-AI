"""
Dashboard Web Server — aiohttp-based API + static HTML serving.

Runs alongside the bot on Railway's port (default 8080).
"""

import os
import json
import time
from datetime import datetime, timezone

from aiohttp import web

from core.utils import get_logger

logger = get_logger(__name__)

_START_TIME = time.time()


class DashboardServer:
    """aiohttp web server for the signal tracking dashboard."""

    def __init__(self, db, signal_tracker, scanner=None, port: int = 8080):
        self.db = db
        self.signal_tracker = signal_tracker
        self.scanner = scanner
        self.port = port
        self.app = web.Application()
        self._setup_routes()

    def _setup_routes(self):
        self.app.router.add_get("/", self._index)
        self.app.router.add_get("/api/signals", self._api_signals)
        self.app.router.add_get("/api/stats", self._api_stats)
        self.app.router.add_get("/api/status", self._api_status)

    async def start(self):
        """Start the web server (non-blocking for asyncio.gather)."""
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        logger.info("Dashboard server started on port %d", self.port)

    async def _index(self, request: web.Request) -> web.Response:
        """Serve the dashboard HTML page."""
        html_path = os.path.join(os.path.dirname(__file__), "index.html")
        try:
            with open(html_path, "r", encoding="utf-8") as f:
                return web.Response(text=f.read(), content_type="text/html")
        except FileNotFoundError:
            return web.Response(text="Dashboard not found", status=404)

    async def _api_signals(self, request: web.Request) -> web.Response:
        """GET /api/signals?status=active&limit=50&offset=0"""
        status = request.query.get("status")
        limit = int(request.query.get("limit", 50))
        offset = int(request.query.get("offset", 0))

        signals = await self.signal_tracker.get_signals(status=status, limit=limit, offset=offset)
        total = await self.signal_tracker.get_signal_count(status=status)

        # Attach real-time current market price for active trades
        if signals:
            crypto_pairs = list({s["pair"] for s in signals if s["status"] in ("active", "tp1_hit", "breakeven") and "/" in s["pair"]})
            logger.info("[DASH] signals=%d, active crypto_pairs=%s, exchange=%s",
                        len(signals), crypto_pairs, bool(self.signal_tracker.exchange))

            current_prices = {}

            if crypto_pairs and self.signal_tracker.exchange:
                ex = self.signal_tracker.exchange
                # Resolve symbols (e.g. BTC/USDT → BTC/USDT:USDT for swap)
                resolved = {p: ex._resolve_symbol(p) for p in crypto_pairs}
                logger.info("[DASH] resolved symbols: %s", resolved)
                try:
                    tickers = await ex.exchange.fetch_tickers(list(resolved.values()))
                    logger.info("[DASH] fetch_tickers OK, got %d tickers", len(tickers))
                    # Map back to original pair names
                    rev = {v: k for k, v in resolved.items()}
                    for sym, t in tickers.items():
                        orig = rev.get(sym, sym)
                        last = t.get("last")
                        if last:
                            current_prices[orig] = last
                except Exception as e:
                    logger.warning("[DASH] fetch_tickers FAILED: %s — falling back to individual", e)
                    # Batch failed — fetch individually using wrapper
                    for pair in crypto_pairs:
                        try:
                            t = await ex.get_ticker(pair)
                            if t.last:
                                current_prices[pair] = t.last
                                logger.info("[DASH] individual ticker OK: %s = %s", pair, t.last)
                        except Exception as e2:
                            logger.warning("[DASH] individual ticker FAILED for %s: %s", pair, e2)
            elif not crypto_pairs:
                logger.info("[DASH] no active crypto pairs to fetch prices for")
            elif not self.signal_tracker.exchange:
                logger.warning("[DASH] signal_tracker.exchange is None — cannot fetch prices")

            logger.info("[DASH] current_prices: %s", current_prices)

            for s in signals:
                if s["status"] in ("active", "tp1_hit", "breakeven"):
                    s["current_price"] = current_prices.get(s["pair"]) or s.get("exit_price") or s.get("entry_price")
                else:
                    s["current_price"] = s.get("exit_price")

        return web.json_response({"signals": signals, "total": total})

    async def _api_stats(self, request: web.Request) -> web.Response:
        """GET /api/stats — overall signal performance."""
        stats = await self.signal_tracker.get_stats()
        return web.json_response(stats)

    async def _api_status(self, request: web.Request) -> web.Response:
        """GET /api/status — bot health check."""
        uptime_s = int(time.time() - _START_TIME)
        hours, remainder = divmod(uptime_s, 3600)
        minutes, seconds = divmod(remainder, 60)

        scan_count = 0
        pairs_count = 0
        if self.scanner:
            scan_count = getattr(self.scanner, "_scan_count", 0)
            if hasattr(self.scanner, "pairs_config"):
                pairs_count = len(self.scanner.pairs_config.get("crypto", []))
            else:
                pairs_count = len(self.scanner.config.get("pairs", {}).get("crypto", []))

        return web.json_response({
            "running": True,
            "uptime": f"{hours}h {minutes}m {seconds}s",
            "scan_count": scan_count,
            "pairs": pairs_count,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
