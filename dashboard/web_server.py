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
        self.app.router.add_get("/api/stats/concepts", self._api_concept_stats)
        self.app.router.add_get("/api/chart/{signal_id}", self._api_chart)
        self.app.router.add_get("/api/status", self._api_status)
        self.app.router.add_get("/api/near-misses", self._api_near_misses)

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
            crypto_pairs = list({s["pair"] for s in signals if s["status"] in ("active", "tp1_hit") and "/" in s["pair"]})

            current_prices = {}

            if crypto_pairs and self.signal_tracker.exchange:
                ex = self.signal_tracker.exchange
                for pair in crypto_pairs:
                    try:
                        t = await ex.get_ticker(pair)
                        if t and t.last:
                            current_prices[pair] = t.last
                    except Exception as e:
                        logger.warning("[DASH] ticker FAILED for %s: %s", pair, e)

            logger.info("[DASH] prices fetched: %s", current_prices)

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

    async def _api_concept_stats(self, request: web.Request) -> web.Response:
        """GET /api/stats/concepts — per-concept performance breakdown."""
        concepts = await self.signal_tracker.get_concept_stats()
        return web.json_response({"concepts": concepts})

    async def _api_chart(self, request: web.Request) -> web.Response:
        """GET /api/chart/{signal_id} — serve chart PNG from DB."""
        try:
            signal_id = int(request.match_info["signal_id"])
        except (ValueError, KeyError):
            return web.Response(text="Invalid signal ID", status=400)

        chart_data = await self.signal_tracker.get_chart(signal_id)
        if not chart_data:
            return web.Response(text="Chart not found", status=404)

        return web.Response(
            body=chart_data,
            content_type="image/png",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    async def _api_near_misses(self, request: web.Request) -> web.Response:
        """GET /api/near-misses?hours=24 — filtered setups that didn't pass quality filters."""
        from decimal import Decimal

        def _clean(d: dict) -> dict:
            """Convert Decimal/datetime to JSON-safe types."""
            for k, v in d.items():
                if isinstance(v, Decimal):
                    d[k] = float(v)
                elif hasattr(v, "isoformat"):
                    d[k] = v.isoformat()
            return d

        hours = int(request.query.get("hours", 24))
        if not self.db or not self.db.is_connected:
            return web.json_response({"items": [], "summary": []})

        try:
            rows = await self.db.fetch(
                """SELECT pair, concept, direction, score, risk_reward,
                          entry_price, stop_loss, reason, confirmation,
                          timeframe, outcome, highest_rr, created_at
                   FROM filtered_signals
                   WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                   ORDER BY created_at DESC
                   LIMIT 200""",
                hours,
            )
            items = [_clean(dict(r)) for r in rows]

            # Summary stats
            summary_rows = await self.db.fetch(
                """SELECT concept,
                          COUNT(*) as total,
                          ROUND(AVG(score)) as avg_score,
                          ROUND(AVG(risk_reward)::numeric, 2) as avg_rr,
                          COUNT(DISTINCT pair) as unique_pairs
                   FROM filtered_signals
                   WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                   GROUP BY concept
                   ORDER BY total DESC""",
                hours,
            )
            summary = [_clean(dict(r)) for r in summary_rows]

            # Reason breakdown
            reason_rows = await self.db.fetch(
                """SELECT reason, COUNT(*) as cnt
                   FROM filtered_signals
                   WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                   GROUP BY reason
                   ORDER BY cnt DESC
                   LIMIT 10""",
                hours,
            )
            reasons = [_clean(dict(r)) for r in reason_rows]

            # Outcome stats (how many filtered setups would have been profitable)
            outcome_rows = await self.db.fetch(
                """SELECT outcome, COUNT(*) as cnt
                   FROM filtered_signals
                   WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                     AND outcome != 'pending'
                   GROUP BY outcome
                   ORDER BY cnt DESC""",
                hours,
            )
            outcomes = [_clean(dict(r)) for r in outcome_rows]

            return web.json_response({
                "items": items,
                "summary": summary,
                "reasons": reasons,
                "outcomes": outcomes,
                "total": len(items),
                "hours": hours,
            })
        except Exception as e:
            logger.error("near-misses API error: %s", e)
            return web.json_response({"items": [], "summary": [], "error": str(e)})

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
