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
        self.app = web.Application(middlewares=[self._cors_middleware])
        self._setup_routes()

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

        # Attach real-time current market price for active trades
        if signals:
            _active = [s for s in signals if s["status"] in ("active", "tp1_hit", "breakeven")]
            crypto_pairs = list({s["pair"] for s in _active if s["pair"].endswith("/USDT") or s["pair"].endswith("/USDC")})
            forex_pairs = list({s["pair"] for s in _active if not s["pair"].endswith("/USDT") and not s["pair"].endswith("/USDC")})

            current_prices = {}

            if crypto_pairs and self.signal_tracker.exchange:
                try:
                    tickers = await self.signal_tracker.exchange.exchange.fetch_tickers(crypto_pairs)
                    current_prices.update({p: t.get("last") for p, t in tickers.items()})
                except Exception as e:
                    logger.debug("Failed to fetch crypto tickers for dashboard: %s", e)

            if forex_pairs and self.signal_tracker.forex_exchange:
                try:
                    tickers = await self.signal_tracker.forex_exchange.exchange.fetch_tickers(forex_pairs)
                    current_prices.update({p: t.get("last") for p, t in tickers.items()})
                except Exception as e:
                    logger.debug("Failed to fetch forex tickers for dashboard: %s", e)

            for s in signals:
                if s["status"] in ("active", "tp1_hit", "breakeven"):
                    price = current_prices.get(s["pair"])
                    if price is None:
                        # Fallback 1: Try to fetch ticker individually
                        try:
                            is_crypto = s["pair"].endswith("/USDT") or s["pair"].endswith("/USDC")
                            ex = self.signal_tracker.exchange if is_crypto else self.signal_tracker.forex_exchange
                            if ex:
                                ticker = await ex.exchange.fetch_ticker(s["pair"])
                                price = ticker.get("last")
                        except Exception:
                            pass
                    
                    # Fallback 2: Exit price (if trailing), Setup 3: Entry price (approximate active marker)
                    s["current_price"] = price or s.get("exit_price") or s.get("entry_price")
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

        return web.json_response({
            "running": True,
            "uptime": f"{hours}h {minutes}m {seconds}s",
            "scan_count": scan_count,
            "pairs": pairs_count,
            "db_connected": db_ok,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
