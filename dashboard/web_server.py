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

# Dashboard API key — set DASHBOARD_API_KEY env var to enable auth
_API_KEY = os.environ.get("DASHBOARD_API_KEY", "")


@web.middleware
async def _auth_middleware(request: web.Request, handler):
    """Auth middleware: Bearer token on /api/*, login page on /.

    Browser flow: / shows login → key saved to localStorage → JS uses Bearer header.
    """
    if not _API_KEY:
        return await handler(request)

    # API routes: check Bearer token header
    # Chart endpoint exempt — <img src> can't send Bearer header
    if request.path.startswith("/api/") and not request.path.startswith("/api/chart/"):
        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {_API_KEY}":
            return web.json_response({"error": "unauthorized"}, status=401)

    return await handler(request)


class DashboardServer:
    """aiohttp web server for the signal tracking dashboard."""

    def __init__(self, db, signal_tracker, scanner=None, port: int = 8080):
        self.db = db
        self.signal_tracker = signal_tracker
        self.scanner = scanner
        self.port = port
        self.app = web.Application(middlewares=[_auth_middleware])
        self._setup_routes()

    def _setup_routes(self):
        self.app.router.add_get("/", self._index)
        self.app.router.add_get("/api/signals", self._api_signals)
        self.app.router.add_get("/api/stats", self._api_stats)
        self.app.router.add_get("/api/stats/concepts", self._api_concept_stats)
        self.app.router.add_get("/api/stats/pairs", self._api_pair_stats)
        self.app.router.add_get("/api/chart/{signal_id}", self._api_chart)
        self.app.router.add_get("/api/status", self._api_status)
        self.app.router.add_get("/api/near-misses", self._api_near_misses)
        self.app.router.add_get("/api/shadow-positions", self._api_shadow_positions)
        self.app.router.add_get("/api/stats/pnl-history", self._api_pnl_history)
        self.app.router.add_get("/api/positions", self._api_positions)
        self.app.router.add_get("/api/trades/history", self._api_trades_history)

    async def start(self):
        """Start the web server (non-blocking for asyncio.gather)."""
        # Ensure DB migrations are applied (adds outcome/take_profit columns if missing)
        if self.db and self.db.is_connected:
            try:
                await self.db.ensure_tables()
                logger.info("Dashboard: DB migration check complete")
            except Exception as e:
                logger.warning("Dashboard: DB migration failed (non-fatal): %s", e)

        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.port)
        await site.start()
        logger.info("Dashboard server started on port %d", self.port)

    async def _index(self, request: web.Request) -> web.Response:
        """Serve dashboard HTML with embedded login gate.

        Auth is handled client-side: JS checks localStorage for key,
        validates via /api/status, shows login form if invalid.
        No /?auth=1 bypass — single page, auth in JS.
        """
        html_path = os.path.join(os.path.dirname(__file__), "index.html")
        try:
            with open(html_path, "r", encoding="utf-8") as f:
                html = f.read()
            # Inject auth requirement flag so JS knows to gate access
            if _API_KEY:
                html = html.replace(
                    '<meta charset="UTF-8">',
                    '<meta charset="UTF-8">\n    <meta name="auth-required" content="true">',
                )
            return web.Response(text=html, content_type="text/html")
        except FileNotFoundError:
            return web.Response(text="Dashboard not found", status=404)

    async def _api_signals(self, request: web.Request) -> web.Response:
        """GET /api/signals?status=active&limit=50&offset=0&hours=24"""
        status = request.query.get("status")
        limit = int(request.query.get("limit", 50))
        offset = int(request.query.get("offset", 0))
        hours_raw = request.query.get("hours")
        hours = int(hours_raw) if hours_raw is not None else None

        pair = request.query.get("pair")
        signals = await self.signal_tracker.get_signals(status=status, limit=limit, offset=offset, hours=hours, pair=pair)
        total = await self.signal_tracker.get_signal_count(status=status, hours=hours, pair=pair)

        # Attach real-time current market price for active trades
        if signals:
            crypto_pairs = list({s["pair"] for s in signals if s["status"] in ("active", "tp1_hit", "tp_mid_hit", "breakeven") and "/" in s["pair"]})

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
                if s["status"] in ("active", "tp1_hit", "tp_mid_hit", "breakeven"):
                    s["current_price"] = current_prices.get(s["pair"]) or s.get("exit_price") or s.get("entry_price")
                else:
                    s["current_price"] = s.get("exit_price")

        return web.json_response({"signals": signals, "total": total})

    async def _api_stats(self, request: web.Request) -> web.Response:
        """GET /api/stats?hours=24 — overall signal performance."""
        hours_raw = request.query.get("hours")
        hours = int(hours_raw) if hours_raw is not None else None
        stats = await self.signal_tracker.get_stats(hours=hours)
        return web.json_response(stats)

    async def _api_concept_stats(self, request: web.Request) -> web.Response:
        """GET /api/stats/concepts?hours=24 — per-concept performance breakdown."""
        hours_raw = request.query.get("hours")
        hours = int(hours_raw) if hours_raw is not None else None
        concepts = await self.signal_tracker.get_concept_stats(hours=hours)
        return web.json_response({"concepts": concepts})

    async def _api_pair_stats(self, request: web.Request) -> web.Response:
        """GET /api/stats/pairs?hours=24 — per-pair (token) performance breakdown."""
        hours_raw = request.query.get("hours")
        hours = int(hours_raw) if hours_raw is not None else None
        pairs = await self.signal_tracker.get_pair_stats(hours=hours)
        return web.json_response({"pairs": pairs})

    async def _api_chart(self, request: web.Request) -> web.Response:
        """GET /api/chart/{signal_id} — serve chart PNG from DB.

        Accepts both integer signal_id (tracked_signals.id) and string
        trade ID (trades.id like 'T20260423031949_e00124ce_ETHUSDT_L').

        For string IDs, bridges via trades.pair + trades.signal_time to
        find matching tracked_signals row with chart_data. This fixes the
        bug where dashboard "İşlem Geçmişi" rows (using trades.id) couldn't
        load charts even when chart_data existed in tracked_signals.
        """
        sig_id_str = request.match_info.get("signal_id", "")
        if not sig_id_str:
            return web.Response(text="Missing signal ID", status=400)

        # 1) Try integer ID — direct lookup in tracked_signals
        try:
            chart_data = await self.signal_tracker.get_chart(int(sig_id_str))
            if chart_data:
                return web.Response(
                    body=chart_data,
                    content_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400"},
                )
            # int but no chart — fall through (might still match via trades?)
        except ValueError:
            pass  # string ID, try trades bridge below

        # 2) String trade ID — bridge: trades → tracked_signals (pair + signal_time match)
        if self.db and self.db.is_connected:
            try:
                trade = await self.db.fetch_one(
                    "SELECT pair, direction, signal_time FROM trades WHERE id = $1",
                    sig_id_str,
                )
                if trade:
                    row = await self.db.fetch_one(
                        """SELECT chart_data FROM tracked_signals
                           WHERE pair = $1 AND direction = $2
                             AND ABS(EXTRACT(EPOCH FROM (signal_time - $3))) < 60
                             AND chart_data IS NOT NULL
                           ORDER BY id DESC LIMIT 1""",
                        trade["pair"], trade["direction"], trade["signal_time"],
                    )
                    if row and row["chart_data"]:
                        return web.Response(
                            body=row["chart_data"],
                            content_type="image/png",
                            headers={"Cache-Control": "public, max-age=86400"},
                        )
            except Exception as e:
                logger.warning("chart bridge query failed for %s: %s", sig_id_str, e)

        return web.Response(text="Chart not found", status=404)

    async def _api_near_misses(self, request: web.Request) -> web.Response:
        """GET /api/near-misses?hours=24 — filtered setups that didn't pass quality filters."""
        logger.info("[NM_API] near-misses endpoint called, hours=%s", request.query.get("hours", "24"))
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
            # pnl_pct may not exist yet if migration hasn't run
            try:
                rows = await self.db.fetch(
                    """SELECT pair, concept, direction, score, risk_reward,
                              entry_price, stop_loss, take_profit, reason, confirmation,
                              timeframe, outcome, outcome_price, highest_rr, pnl_pct, created_at
                       FROM filtered_signals
                       WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                       ORDER BY created_at DESC
                       LIMIT 1000""",
                    hours,
                )
            except Exception:
                rows = await self.db.fetch(
                    """SELECT pair, concept, direction, score, risk_reward,
                              entry_price, stop_loss, take_profit, reason, confirmation,
                              timeframe, outcome, outcome_price, highest_rr, 0 as pnl_pct, created_at
                       FROM filtered_signals
                       WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                       ORDER BY created_at DESC
                       LIMIT 200""",
                    hours,
                )
            items = [_clean(dict(r)) for r in rows]

            # Fetch live prices for active near-miss pairs
            if items and self.signal_tracker and self.signal_tracker.exchange:
                ex = self.signal_tracker.exchange
                pairs_needed = list({it["pair"] for it in items if it.get("outcome") in ("pending", "entry_reached", "tp1_hit")})
                price_map = {}
                for pair in pairs_needed:
                    try:
                        t = await ex.get_ticker(pair)
                        if t and t.last:
                            price_map[pair] = t.last
                    except Exception:
                        pass
                for it in items:
                    if it["pair"] in price_map and it.get("outcome") in ("pending", "entry_reached", "tp1_hit"):
                        it["current_price"] = price_map[it["pair"]]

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

            # Reason breakdown (simple)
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

            # Reason category breakdown with PnL (all-time, resolved only)
            reason_perf_rows = await self.db.fetch(
                """SELECT
                    CASE
                        WHEN reason LIKE '%non_wl_volume%' THEN 'non_wl_volume'
                        WHEN reason LIKE '%counter_trend%' THEN 'counter_trend'
                        WHEN reason LIKE '%btc_conflict%' THEN 'btc_conflict'
                        WHEN reason LIKE '%zone_touch_no_confirm%' THEN 'zone_touch'
                        WHEN reason LIKE '%1h_observation%' THEN '1h_obs'
                        WHEN reason LIKE '%4h_observation%' THEN '4h_obs'
                        WHEN reason LIKE '%nearmiss_pair%' THEN 'nearmiss_pair'
                        WHEN reason LIKE '%nearmiss_concept%' THEN 'nearmiss_concept'
                        WHEN reason LIKE '%ifvg_pinbar%' THEN 'ifvg_pinbar'
                        WHEN reason LIKE '%zone_dedup%' THEN 'zone_dedup'
                        WHEN reason LIKE '%validation%' THEN 'validation'
                        WHEN reason LIKE '%disp_ob_migrated%' THEN 'disp_ob'
                        WHEN reason LIKE '%score%' AND reason LIKE '%<70%' THEN 'score_below_70'
                        WHEN reason LIKE '%1h_migrated%' THEN '1h_obs'
                        WHEN reason LIKE '%ct_reject_migrated%' THEN 'counter_trend'
                        WHEN reason LIKE '%reanalysis_fail%' THEN 'reanalysis_fail'
                        WHEN reason LIKE '%nearmiss_tier%' THEN 'tier_filtered'
                        ELSE 'other'
                    END as category,
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE outcome = 'sl_hit') as sl,
                    COUNT(*) FILTER (WHERE outcome = 'tp2_hit') as tp2,
                    COUNT(*) FILTER (WHERE outcome = 'be_exit') as be,
                    COALESCE(SUM(pnl_pct) FILTER (WHERE outcome IN ('sl_hit','tp2_hit','be_exit')), 0) as total_pnl,
                    COUNT(*) FILTER (WHERE outcome IN ('sl_hit','tp2_hit','be_exit')) as resolved
                   FROM filtered_signals
                   WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                   GROUP BY category
                   ORDER BY total_pnl DESC""",
                hours,
            )
            reason_perf = []
            for r in reason_perf_rows:
                d = _clean(dict(r))
                res = d["resolved"]
                d["wr"] = round((res - d["sl"]) / res * 100) if res > 0 else 0
                d["tp2_rate"] = round(d["tp2"] / res * 100) if res > 0 else 0
                d["avg_pnl"] = round(d["total_pnl"] / res, 2) if res > 0 else 0
                reason_perf.append(d)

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

            # Build outcome stats for stat cards
            outcome_map = {o["outcome"]: o["cnt"] for o in outcomes}
            # 3-TP system: tp_mid_hit (open intermediate state), breakeven_after_mid (terminal +0.77R)
            nm_tp1 = outcome_map.get("tp1_hit", 0)
            nm_tp_mid = outcome_map.get("tp_mid_hit", 0)
            nm_tp2 = outcome_map.get("tp2_hit", 0)
            nm_be = outcome_map.get("be_exit", 0) + outcome_map.get("breakeven", 0)
            nm_be_mid = outcome_map.get("breakeven_after_mid", 0)
            nm_wins = nm_tp1 + nm_tp_mid + nm_tp2 + nm_be + nm_be_mid
            nm_losses = outcome_map.get("sl_hit", 0)
            # tp1_hit ve tp_mid_hit hala open (TP_mid/TP_final bekleniyor)
            nm_active = outcome_map.get("entry_reached", 0) + nm_tp1 + nm_tp_mid
            nm_expired = outcome_map.get("expired", 0)
            # Terminal outcomes: tp2_hit, be (after tp1), be_after_mid, sl
            nm_total_resolved = nm_tp2 + nm_be + nm_be_mid + nm_losses
            nm_wr = round((nm_tp2 + nm_be + nm_be_mid) / nm_total_resolved * 100) if nm_total_resolved > 0 else 0

            # Total PnL from resolved near-misses (in R)
            try:
                pnl_row = await self.db.fetch_one(
                    """SELECT COALESCE(SUM(pnl_pct), 0) as total_pnl
                       FROM filtered_signals
                       WHERE created_at > NOW() - INTERVAL '1 hour' * $1
                         AND outcome IN ('tp1_hit', 'tp_mid_hit', 'tp2_hit', 'be_exit', 'breakeven', 'breakeven_after_mid', 'sl_hit')""",
                    hours,
                )
                nm_total_pnl = round(float(pnl_row["total_pnl"]), 2) if pnl_row else 0
            except Exception:
                nm_total_pnl = 0

            outcome_stats = {
                "wins": nm_wins,
                "tp1": nm_tp1,
                "tp_mid": nm_tp_mid,            # YENİ — 3-TP open state
                "tp2": nm_tp2,
                "be": nm_be,
                "be_after_mid": nm_be_mid,      # YENİ — 3-TP terminal +0.77R
                "losses": nm_losses,
                "active": nm_active,
                "expired": nm_expired,
                "win_rate": nm_wr,
                "total_resolved": nm_total_resolved,
                "total_pnl_pct": nm_total_pnl,
            }

            logger.info("[NM_API] returning %d items, %d summary groups", len(items), len(summary))
            return web.json_response({
                "items": items,
                "summary": summary,
                "reasons": reasons,
                "reason_performance": reason_perf,
                "outcomes": outcomes,
                "outcome_stats": outcome_stats,
                "total": len(items),
                "hours": hours,
            })
        except Exception as e:
            logger.error("[NM_API] near-misses API error: %s", e, exc_info=True)
            return web.json_response({"items": [], "summary": [], "error": str(e)})

    async def _api_shadow_positions(self, request: web.Request) -> web.Response:
        """GET /api/shadow-positions — BTC counter-trend shadow trades from tracked_signals."""
        from decimal import Decimal

        def _clean(d: dict) -> dict:
            for k, v in d.items():
                if isinstance(v, Decimal):
                    d[k] = float(v)
                elif hasattr(v, "isoformat"):
                    d[k] = v.isoformat()
            return d

        if not self.db or not self.db.is_connected:
            return web.json_response({"active": [], "resolved": [], "stats": {}})

        try:
            # Active shadow positions (BTC counter-trend, still open)
            active_rows = await self.db.fetch(
                """SELECT id, pair, strategy_name as concept, direction,
                          confidence as score, risk_reward,
                          entry_price, stop_loss, take_profit,
                          highest_rr, signal_time as created_at
                   FROM tracked_signals
                   WHERE status IN ('shadow', 'shadow_tp1')
                   ORDER BY signal_time DESC
                   LIMIT 50""",
            )
            active = [_clean(dict(r)) for r in active_rows]

            # Fetch live prices for active shadow positions
            if active and self.signal_tracker and self.signal_tracker.exchange:
                ex = self.signal_tracker.exchange
                pairs_needed = list({a["pair"] for a in active})
                for pair in pairs_needed:
                    try:
                        t = await ex.get_ticker(pair)
                        if t and t.last:
                            for a in active:
                                if a["pair"] == pair:
                                    a["current_price"] = t.last
                                    # Calculate live RR
                                    risk = abs(a["entry_price"] - a["stop_loss"])
                                    if risk > 0:
                                        if a["direction"] == "long":
                                            a["live_rr"] = round((t.last - a["entry_price"]) / risk, 2)
                                        else:
                                            a["live_rr"] = round((a["entry_price"] - t.last) / risk, 2)
                    except Exception:
                        pass

            # Resolved shadow positions (last 7 days)
            resolved_rows = await self.db.fetch(
                """SELECT id, pair, strategy_name as concept, direction,
                          confidence as score, risk_reward,
                          entry_price, stop_loss, take_profit, status,
                          exit_price, pnl_pct, highest_rr, signal_time as created_at
                   FROM tracked_signals
                   WHERE status IN ('shadow_tp1', 'shadow_tp2', 'shadow_be', 'shadow_sl', 'shadow_expired')
                     AND signal_time > NOW() - INTERVAL '7 days'
                   ORDER BY signal_time DESC
                   LIMIT 50""",
            )
            resolved = [_clean(dict(r)) for r in resolved_rows]

            # Stats
            stats_row = await self.db.fetch_one(
                """SELECT
                       COUNT(*) FILTER (WHERE status LIKE 'shadow_tp%') as wins,
                       COUNT(*) FILTER (WHERE status = 'shadow_sl') as losses,
                       COUNT(*) FILTER (WHERE status IN ('shadow', 'shadow_tp1')) as active_count,
                       COUNT(*) FILTER (WHERE status = 'shadow_be') as be,
                       ROUND(AVG(highest_rr) FILTER (WHERE status LIKE 'shadow_tp%')::numeric, 2) as avg_win_rr,
                       ROUND(AVG(confidence) FILTER (WHERE status LIKE 'shadow_tp%')::numeric, 0) as avg_win_score,
                       ROUND(AVG(confidence) FILTER (WHERE status = 'shadow_sl')::numeric, 0) as avg_loss_score
                   FROM tracked_signals
                   WHERE status LIKE 'shadow%'
                     AND signal_time > NOW() - INTERVAL '30 days'""",
            )
            stats = _clean(dict(stats_row)) if stats_row else {}
            total = (stats.get("wins") or 0) + (stats.get("losses") or 0) + (stats.get("be") or 0)
            stats["win_rate"] = round(((stats.get("wins") or 0) + (stats.get("be") or 0)) / total * 100) if total > 0 else 0

            return web.json_response({
                "active": active,
                "resolved": resolved,
                "stats": stats,
            })
        except Exception as e:
            logger.error("shadow-positions API error: %s", e)
            return web.json_response({"active": [], "resolved": [], "stats": {}, "error": str(e)})

    async def _api_pnl_history(self, request: web.Request) -> web.Response:
        """GET /api/stats/pnl-history — cumulative PnL time-series for equity curve."""
        from decimal import Decimal

        if not self.db or not self.db.is_connected:
            return web.json_response({"daily": [], "trades": []})

        FEE_ROUND_TRIP = 0.013 / 100.0  # 0.0065% per side * 2

        try:
            rows = await self.db.fetch(
                """SELECT signal_time, pair, strategy_name as concept,
                          entry_price, stop_loss, pnl_pct
                   FROM tracked_signals
                   WHERE pnl_pct IS NOT NULL
                     AND status NOT LIKE 'shadow%'
                     AND status != 'active'
                   ORDER BY signal_time ASC"""
            )

            trades = []
            cumulative = 0.0
            daily_map = {}  # date_str -> {cumulative, count}

            for r in rows:
                entry = float(r["entry_price"])
                sl = float(r["stop_loss"])
                risk = abs(entry - sl)
                if risk <= 0:
                    continue

                pnl_r = float(r["pnl_pct"]) / 100.0 * entry / risk
                fee_r = FEE_ROUND_TRIP * entry / risk
                net_r = round(pnl_r - fee_r, 3)
                cumulative = round(cumulative + net_r, 3)

                dt = r["signal_time"]
                date_str = dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt)[:10]
                time_str = dt.isoformat() if hasattr(dt, "isoformat") else str(dt)

                trades.append({
                    "date": time_str,
                    "pair": r["pair"],
                    "concept": r["concept"],
                    "pnl_r": net_r,
                    "cumulative_pnl_r": cumulative,
                })

                daily_map[date_str] = {
                    "cumulative_pnl_r": cumulative,
                    "trade_count": daily_map.get(date_str, {}).get("trade_count", 0) + 1,
                }

            daily = [
                {"date": d, "cumulative_pnl_r": v["cumulative_pnl_r"], "trade_count": v["trade_count"]}
                for d, v in daily_map.items()
            ]

            return web.json_response({"daily": daily, "trades": trades})
        except Exception as e:
            logger.error("pnl-history API error: %s", e)
            return web.json_response({"daily": [], "trades": [], "error": str(e)})

    async def _api_positions(self, request: web.Request) -> web.Response:
        """GET /api/positions — live exchange positions with lifecycle state."""
        if not self.scanner or not getattr(self.scanner, "exchange", None):
            return web.json_response({"positions": [], "summary": {}})

        exchange = self.scanner.exchange
        pm = getattr(self.scanner, "position_manager", None)
        trail_state = pm._trail_state if pm else {}

        try:
            raw_positions = await exchange.get_open_positions()
        except Exception as e:
            logger.error("positions API: fetch failed: %s", e)
            return web.json_response({"positions": [], "summary": {}, "error": str(e)})

        positions = []
        total_pnl = 0.0
        total_notional = 0.0
        long_count = 0
        short_count = 0

        for pos in raw_positions:
            symbol = pos.symbol
            base_symbol = symbol.split(":")[0] if ":" in symbol else symbol
            swap_symbol = symbol if ":" in symbol else f"{symbol}:USDT"

            # Match trail_state — try all formats (clean, swap, exact)
            trail = (
                trail_state.get(symbol)
                or trail_state.get(base_symbol)
                or trail_state.get(swap_symbol)
                or {}
            )

            # Only show bot-managed positions (registered via register_trade)
            # Legacy/manual positions lack tp1/tp2/initial_sl
            if not trail or (not trail.get("tp1") and not trail.get("initial_sl")):
                continue

            # Current price
            try:
                ticker = await exchange.get_ticker(symbol)
                current_price = ticker.last
            except Exception:
                current_price = pos.entry_price

            # R multiple
            initial_sl = trail.get("initial_sl") or pos.stop_loss or 0
            risk = abs(pos.entry_price - initial_sl) if initial_sl else 0
            r_multiple = 0.0
            if risk > 0:
                if pos.side == "long":
                    r_multiple = (current_price - pos.entry_price) / risk
                else:
                    r_multiple = (pos.entry_price - current_price) / risk

            notional = pos.amount * current_price
            total_pnl += pos.unrealized_pnl
            total_notional += notional
            if pos.side == "long":
                long_count += 1
            else:
                short_count += 1

            # Status text
            if trail.get("tp1_taken"):
                status = "TP1 hit, BE aktif"
            elif trail.get("sl_order_id"):
                status = "Aktif"
            elif trail.get("initial_sl") and not trail.get("sl_order_id"):
                status = "Plan beklemede"
            else:
                status = "Manuel"

            positions.append({
                "symbol": base_symbol,
                "side": pos.side,
                "entry_price": pos.entry_price,
                "current_price": current_price,
                "amount": pos.amount,
                "notional_usdt": round(notional, 2),
                "leverage": pos.leverage,
                "unrealized_pnl": round(pos.unrealized_pnl, 2),
                "r_multiple": round(r_multiple, 2),
                "liquidation_price": pos.liquidation_price,
                "tp1_taken": trail.get("tp1_taken", False),
                "be_moved": trail.get("be_moved", False),
                "sl_order_id": trail.get("sl_order_id", ""),
                "tp1_order_id": trail.get("tp1_order_id", ""),
                "tp2_order_id": trail.get("tp2_order_id", ""),
                "initial_sl": initial_sl,
                "tp1": trail.get("tp1"),
                "tp2": trail.get("tp2"),
                "status": status,
                "opened_at": pos.timestamp or "",
            })

        return web.json_response({
            "positions": positions,
            "summary": {
                "total_positions": len(positions),
                "total_pnl_usdt": round(total_pnl, 2),
                "total_notional": round(total_notional, 2),
                "long_count": long_count,
                "short_count": short_count,
            },
        })

    async def _api_trades_history(self, request: web.Request) -> web.Response:
        """GET /api/trades/history — bot-executed closed trades with real PnL.

        Returns actual exchange-fill trades recorded from position lifecycle
        (not signal_tracker price-cross outcomes). Shows tracking fidelity:
        signal said TP2 → did bot really capture TP2 PnL?
        """
        if not self.db or not self.db.is_connected:
            return web.json_response({"trades": [], "summary": {}})

        try:
            limit = int(request.query.get("limit", "200"))
        except ValueError:
            limit = 200

        try:
            rows = await self.db.fetch(
                """SELECT id, pair, direction, entry_price, stop_loss, take_profit,
                          exit_price, exit_reason, pnl, pnl_pct, fees,
                          fill_time, exit_time, strategy_name, confidence,
                          leverage, amount
                   FROM trades
                   WHERE status IN ('closed', 'partial_close')
                   ORDER BY exit_time DESC NULLS LAST
                   LIMIT $1""",
                limit,
            )

            trades = []
            total_pnl = 0.0
            total_r = 0.0
            wins = 0
            losses = 0
            be_count = 0

            for r in rows:
                entry = float(r["entry_price"] or 0)
                sl = float(r["stop_loss"] or 0)
                exit_px = float(r["exit_price"] or 0)
                pnl = float(r["pnl"] or 0)
                pnl_pct = float(r["pnl_pct"] or 0)
                fees = float(r["fees"] or 0)
                reason = r["exit_reason"] or ""

                # R multiple based on risk distance.
                # Prefer pnl/(risk_distance*amount) when amount known; otherwise
                # derive from pnl_pct so legacy rows (amount=NULL) still show R.
                risk_distance = abs(entry - sl) if (entry and sl) else 0
                amount = float(r["amount"] or 0)
                r_mult = 0.0
                if risk_distance > 0 and amount > 0:
                    r_mult = round(pnl / (risk_distance * amount), 3)
                elif risk_distance > 0 and entry > 0 and pnl_pct:
                    r_mult = round((pnl_pct / 100.0) * entry / risk_distance, 3)

                total_pnl += pnl
                total_r += r_mult

                if reason in ("tp1_hit", "tp2_hit"):
                    wins += 1
                elif reason == "sl_hit":
                    losses += 1
                elif reason in ("be_exit", "tp2_or_be"):
                    be_count += 1

                trades.append({
                    "id": r["id"],
                    "pair": r["pair"],
                    "direction": r["direction"],
                    "entry_price": entry,
                    "stop_loss": sl,
                    "exit_price": exit_px,
                    "exit_reason": reason,
                    "pnl": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "r_multiple": r_mult,
                    "fees": round(fees, 4),
                    "fill_time": r["fill_time"].isoformat() if r["fill_time"] else None,
                    "exit_time": r["exit_time"].isoformat() if r["exit_time"] else None,
                    "strategy_name": r["strategy_name"],
                    "confidence": r["confidence"],
                    "leverage": r["leverage"],
                    "amount": amount,
                })

            resolved = wins + losses + be_count
            # WR: BE sayılmaz, sadece TP/SL
            tp_sl_total = wins + losses
            wr = round(wins / tp_sl_total * 100, 1) if tp_sl_total > 0 else 0.0
            # WR dahil BE (BE=win sayılır gibi)
            wr_with_be = round((wins + be_count) / resolved * 100, 1) if resolved > 0 else 0.0

            return web.json_response({
                "trades": trades,
                "summary": {
                    "total_trades": resolved,
                    "total_pnl": round(total_pnl, 2),
                    "total_r": round(total_r, 2),
                    "wins": wins,
                    "losses": losses,
                    "be_count": be_count,
                    "win_rate": wr,                  # TP/SL only
                    "win_rate_with_be": wr_with_be,  # TP+BE / total
                },
            })
        except Exception as e:
            logger.error("trades/history API error: %s", e)
            return web.json_response({"trades": [], "summary": {}, "error": str(e)})

    async def _api_status(self, request: web.Request) -> web.Response:
        """GET /api/status — bot health check with real connectivity info."""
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

        # Real connectivity checks
        db_ok = bool(self.db and self.db.is_connected)
        exchange_ok = bool(self.signal_tracker and self.signal_tracker.exchange)

        status_code = 200 if db_ok else 503

        return web.json_response({
            "running": True,
            "uptime": f"{hours}h {minutes}m {seconds}s",
            "scan_count": scan_count,
            "pairs": pairs_count,
            "db": db_ok,
            "exchange": exchange_ok,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }, status=status_code)
