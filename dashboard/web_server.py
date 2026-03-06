"""
Dashboard Web Server — aiohttp-based API + static HTML serving.

Runs alongside the bot on Railway's port (default 8080).
"""

import os
import json
import time
import asyncio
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
        self.app = web.Application(middlewares=[self._cors_middleware])
        self._setup_routes()
        # Price cache: {pair: price} — updated every 60s by background task
        self._price_cache: dict[str, float] = {}
        self._price_cache_updated: float = 0

    @web.middleware
    async def _cors_middleware(self, request: web.Request, handler):
        """Add basic CORS headers to all responses."""
        if request.method == "OPTIONS":
            response = web.Response(status=204)
        else:
            response = await handler(request)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        return response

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
        # Start background price updater
        asyncio.create_task(self._price_update_loop())

    async def _price_update_loop(self):
        """Background task: fetch all active pairs' prices every 60s."""
        # Wait for exchange to be ready on startup
        await asyncio.sleep(30)
        while True:
            try:
                await self._refresh_prices()
            except Exception as e:
                logger.warning("Price update loop error: %s", e)
            await asyncio.sleep(60)

    async def _refresh_prices(self):
        """Fetch current prices for all active signal pairs."""
        if not self.signal_tracker.db or not self.signal_tracker.db.is_connected:
            return

        # Fetch ALL signals (not just "active") so we get tp1_hit and breakeven too
        try:
            signals = await self.signal_tracker.get_signals(limit=100, offset=0)
        except Exception:
            return

        active_pairs = {s["pair"] for s in signals if s.get("status") in ("active", "tp1_hit", "breakeven")}
        if not active_pairs:
            return

        crypto_pairs = [p for p in active_pairs if p.endswith("/USDT") or p.endswith("/USDC")]
        forex_pairs = [p for p in active_pairs if p not in crypto_pairs]

        fetched = 0

        if crypto_pairs and self.signal_tracker.exchange:
            try:
                tickers = await asyncio.wait_for(
                    self.signal_tracker.exchange.exchange.fetch_tickers(crypto_pairs),
                    timeout=10,
                )
                for p, t in tickers.items():
                    price = t.get("last")
                    if price:
                        self._price_cache[p] = price
                        fetched += 1
            except asyncio.TimeoutError:
                logger.warning("Dashboard price refresh timed out (crypto)")
            except Exception as e:
                logger.warning("Dashboard price refresh failed (crypto): %s", e)

        if forex_pairs and self.signal_tracker.forex_exchange:
            try:
                tickers = await asyncio.wait_for(
                    self.signal_tracker.forex_exchange.exchange.fetch_tickers(forex_pairs),
                    timeout=10,
                )
                for p, t in tickers.items():
                    price = t.get("last")
                    if price:
                        self._price_cache[p] = price
                        fetched += 1
            except asyncio.TimeoutError:
                logger.warning("Dashboard price refresh timed out (forex)")
            except Exception as e:
                logger.warning("Dashboard price refresh failed (forex): %s", e)

        self._price_cache_updated = time.time()
        if fetched > 0:
            logger.info("Dashboard prices refreshed: %d/%d pairs", fetched, len(active_pairs))
        else:
            logger.warning("Dashboard price refresh: 0 pairs updated (active: %s)", list(active_pairs))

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
        try:
            limit = int(request.query.get("limit", 50))
        except (ValueError, TypeError):
            limit = 50
        try:
            offset = int(request.query.get("offset", 0))
        except (ValueError, TypeError):
            offset = 0

        signals = await self.signal_tracker.get_signals(status=status, limit=limit, offset=offset)
        total = await self.signal_tracker.get_signal_count(status=status)

        # Attach current price from background cache (updated every 60s)
        if signals:
            for s in signals:
                if s["status"] in ("active", "tp1_hit", "breakeven"):
                    price = self._price_cache.get(s["pair"])
                    s["current_price"] = price or s.get("exit_price") or s.get("entry_price")
                    if not price:
                        s["price_stale"] = True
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
            pairs_count = len(self.scanner.pairs_config.get("crypto", [])) if hasattr(self.scanner, "pairs_config") else 0

        db_ok = self.db.is_connected if self.db else False

        price_age = int(time.time() - self._price_cache_updated) if self._price_cache_updated else -1

        return web.json_response({
            "running": True,
            "uptime": f"{hours}h {minutes}m {seconds}s",
            "scan_count": scan_count,
            "pairs": pairs_count,
            "db_connected": db_ok,
            "price_cache_count": len(self._price_cache),
            "price_cache_age_s": price_age,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
