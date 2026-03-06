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
        # Price cache: {pair: price} — avoid fetching more than once per 60s
        self._price_cache: dict[str, float] = {}
        self._price_cache_time: float = 0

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

    async def _fetch_prices(self, pairs: list[str]) -> dict[str, float]:
        """Fetch current prices for pairs. Uses 60s cache to avoid spam."""
        now = time.time()
        if now - self._price_cache_time < 60 and self._price_cache:
            return dict(self._price_cache)

        # Fresh fetch
        prices: dict[str, float] = {}

        crypto_pairs = [p for p in pairs if "/" in p]

        if crypto_pairs and self.signal_tracker.exchange:
            try:
                tickers = await asyncio.wait_for(
                    self.signal_tracker.exchange.exchange.fetch_tickers(crypto_pairs),
                    timeout=10,
                )
                for p, t in tickers.items():
                    last = t.get("last")
                    if last:
                        prices[p] = last
            except Exception as e:
                logger.warning("Dashboard fetch_tickers failed: %s", e)

        # Individual fallback for pairs that failed
        for p in pairs:
            if p in prices:
                continue
            try:
                ex = self.signal_tracker.exchange
                if ex:
                    ticker = await asyncio.wait_for(
                        ex.exchange.fetch_ticker(p),
                        timeout=5,
                    )
                    last = ticker.get("last")
                    if last:
                        prices[p] = last
            except Exception:
                pass

        if prices:
            self._price_cache = prices
            self._price_cache_time = now
            logger.info("Dashboard prices updated: %d pairs", len(prices))

        return prices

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

        # Attach current market prices
        if signals:
            active_pairs = list({
                s["pair"] for s in signals
                if s.get("status") in ("active", "tp1_hit", "breakeven")
            })

            current_prices = await self._fetch_prices(active_pairs) if active_pairs else {}

            for s in signals:
                if s["status"] in ("active", "tp1_hit", "breakeven"):
                    price = current_prices.get(s["pair"])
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
        price_age = int(time.time() - self._price_cache_time) if self._price_cache_time else -1

        return web.json_response({
            "running": True,
            "uptime": f"{hours}h {minutes}m {seconds}s",
            "scan_count": scan_count,
            "pairs": pairs_count,
            "db_connected": db_ok,
            "price_cache": len(self._price_cache),
            "price_age_s": price_age,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
