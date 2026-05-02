"""
Market Scanner — main async loop that scans pairs and generates signals.

Orchestrates: fetch data → core analysis → strategy → signal → notify/execute.
Also monitors positions, connections, and config changes.
"""

import asyncio
import os
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from core.utils import get_logger, load_json_config
from core.signal_engine import load_strategy, Signal
from core.signal_validator import collapse_tp1
from exchange.base_exchange import BaseExchange
from execution.order_manager import OrderManager
from execution.position_manager import PositionManager
from execution.trade_journal import TradeJournal
from notifications.telegram_bot import TelegramBot
from notifications.approval_handler import ApprovalHandler
from scanner.pair_fetcher import PairFetcher

logger = get_logger(__name__)

# ─── Parity logging (Bitget vs Lighter A/B diffing) ──────────────────────
# Enabled via env var PARITY_LOG=1. Emits structured log lines that can be
# diffed between the two bots to pinpoint where they diverge. Purely
# additive — no side effects on signal flow. All helpers are try/except-
# guarded so a log failure cannot break scanning.
_PARITY_LOG_ENABLED = os.environ.get("PARITY_LOG", "0") in ("1", "true", "True", "yes", "on")


def _parity_bar(pair: str, tf: str, df) -> None:
    """Log a bar-fingerprint line for parity diffing. No-op if disabled."""
    if not _PARITY_LOG_ENABLED:
        return
    try:
        if df is None or len(df) == 0:
            return
        last_ts = int(df.index[-1].timestamp())
        last_o = float(df["open"].iloc[-1])
        last_h = float(df["high"].iloc[-1])
        last_l = float(df["low"].iloc[-1])
        last_c = float(df["close"].iloc[-1])
        import hashlib
        fp = hashlib.md5(df.tail(10).to_numpy().tobytes()).hexdigest()[:8]
        logger.info(
            "[PARITY-BAR] %s %s bars=%d last_ts=%d o=%.8g h=%.8g l=%.8g c=%.8g sha=%s",
            pair, tf, len(df), last_ts, last_o, last_h, last_l, last_c, fp,
        )
    except Exception:
        pass


def _parity_sig(
    pair: str,
    hier: str,
    concept: str,
    direction: str,
    score,
    rr,
    entry,
    sl,
    tps,
    outcome: str,
    reason: str = "",
) -> None:
    """Log a signal event for parity diffing. No-op if disabled."""
    if not _PARITY_LOG_ENABLED:
        return
    try:
        tp1 = float(tps[0]) if tps and len(tps) >= 1 else 0.0
        tp2 = float(tps[1]) if tps and len(tps) >= 2 else 0.0
        logger.info(
            "[PARITY-SIG] %s %s concept=%s dir=%s score=%s rr=%s entry=%.8g sl=%.8g tp1=%.8g tp2=%.8g outcome=%s reason=%s",
            pair, hier, concept, direction, score, rr,
            float(entry), float(sl), tp1, tp2, outcome, reason,
        )
    except Exception:
        pass


# Scan loop: iterate these hierarchies per pair (order = priority)
# Each hierarchy has a cooldown (seconds) based on LTF — no point rescanning
# before a new candle forms.
SCAN_HIERARCHIES = [
    {"htf": "4h", "mtf": "1h", "ltf": "15m", "cooldown": 60},     # 1 min — match backtest/analysis_interval
    {"htf": "1d", "mtf": "4h", "ltf": "1h",  "cooldown": 900},    # 15 min — swing
    {"htf": "1w", "mtf": "1d", "ltf": "4h",  "cooldown": 3600},   # 1 hour — position
]

# After sending a signal for a pair, don't send another for this many seconds.
# Prevents spam when price doesn't move and same setup keeps triggering.
SIGNAL_PAIR_COOLDOWN = 900  # 15 min (was 1h — too aggressive, backtest has no pair cooldown)

# Same pair + same strategy + same direction + similar SL zone = duplicate.
# If SL moved significantly (>2x risk), it's a new setup — allow it.
DUPLICATE_MEMORY_HOURS = 4  # Remember last signal for 4 hours

# Zone dedup: same zone fingerprint blocked for N hours (was permanent, now 6h)
# Backtest data: 0-6h repeats 64% WR (bad), 6h+ repeats 87-91% WR (good)
ZONE_DEDUP_HOURS = 6

# 4h cooldown after SL hit — aligned with backtest (prevents revenge trading)
SL_COOLDOWN_SECONDS = 4 * 3600  # 4 hours

# After PA Engine says "no setup" for a pair+hierarchy, skip briefly.
# With PA Engine (no LLM), scans are fast (~50ms) so short cooldown is fine.
NO_SETUP_COOLDOWN = 60  # 1 minute (was 600 — aligned with backtest)

# Max concurrent AI calls during batch scan (prevents API rate-limit issues)
MAX_CONCURRENT_AI_SCANS = 5

# All unique TFs needed for multi-hierarchy scanning
ALL_SCAN_TFS = ["5m", "15m", "1h", "4h", "1d", "1w"]

# Forex: separate TF hierarchies (5m/15m/1h)
FOREX_SCAN_HIERARCHIES = [
    {"htf": "1h", "mtf": "15m", "ltf": "5m", "cooldown": 300},  # 5 min
]
FOREX_ALL_SCAN_TFS = ["5m", "15m", "1h"]

# Correlation groups — assets in the same group count toward max_correlated_trades
_MAJOR_CORR_GROUP = {
    "BTC": "btc_group",
    "ETH": "eth_group",
    "SOL": "eth_group",    # SOL highly correlated with ETH
    "AVAX": "eth_group",
    "MATIC": "eth_group",
    "DOT": "eth_group",
    "LINK": "eth_group",
    "NEAR": "eth_group",
    "ARB": "eth_group",
    "OP": "eth_group",
}

# TF display names for Telegram messages
TF_DISPLAY_NAMES = {
    "15m": "15 Dakika",
    "1h": "1 Saat",
    "4h": "4 Saat",
    "1d": "1 Gün",
    "1w": "1 Hafta",
}


# ── Setup expiry defaults (seconds after analysis) ──
SETUP_EXPIRY_CRYPTO = 28800  # 8 hours — LimitWatcher: limit setups monitored in background
SETUP_EXPIRY_FOREX = 7200    # 2 hours

# Entry zone buffer defaults (percentage around entry_price)
ZONE_BUFFER_PCT_CRYPTO = 0.15
ZONE_BUFFER_PCT_FOREX = 0.05


@dataclass
class TradeSetup:
    """A trade setup identified during analysis, waiting for price to reach entry zone."""

    pair: str
    market_type: str               # "crypto" / "forex"
    setup_id: str                  # "{pair}_{direction}_{strategy}_{ts}"
    direction: str                 # "long" / "short"
    entry_zone_low: float
    entry_zone_high: float
    stop_loss: float
    take_profit: list[float]
    risk_reward: float
    confidence_score: int
    strategy_name: str
    trigger_reason: str
    timeframe: str
    scan_htf: str
    scan_mtf: str
    scan_ltf: str
    ai_analysis: Optional[dict] = None
    confidence_breakdown: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    # Limit entry fields
    limit_entry_price: Optional[float] = None
    limit_stop_loss: Optional[float] = None
    limit_take_profit: Optional[list[float]] = None
    limit_reason: Optional[str] = None
    # Lifecycle
    analysis_timestamp: float = 0.0
    expiry_timestamp: float = 0.0
    notified: bool = False
    notified_timestamp: float = 0.0

    def is_expired(self, now: float) -> bool:
        return now >= self.expiry_timestamp

    def price_in_zone(self, price: float) -> bool:
        """Check if current price is within the entry zone."""
        return self.entry_zone_low <= price <= self.entry_zone_high


def derive_entry_zone(
    entry_price: float,
    stop_loss: float,
    direction: str,
    market_type: str,
    buffer_pct: float | None = None,
) -> tuple[float, float]:
    """Derive entry zone from AI's single entry_price.

    Creates a band around entry_price, clamped so zone doesn't cross SL.
    """
    if buffer_pct is None:
        buffer_pct = ZONE_BUFFER_PCT_FOREX if market_type == "forex" else ZONE_BUFFER_PCT_CRYPTO
    buffer = entry_price * (buffer_pct / 100)

    low = entry_price - buffer
    high = entry_price + buffer

    # Clamp: zone must not cross stop loss
    if direction == "long":
        low = max(low, stop_loss * 1.001)
    else:
        high = min(high, stop_loss * 0.999)

    return (low, high)


class MarketScanner:
    """Main scanner that ties everything together."""

    def __init__(
        self,
        config_path: str = "config/config.json",
        pairs_path: str = "config/pairs.json",
        risk_path: str = "config/risk_config.json",
    ):
        self.config_path = config_path
        self.pairs_path = pairs_path
        self.risk_path = risk_path

        # Will be initialized in start()
        self.config: dict = {}
        self.pairs_config: dict = {}
        self.risk_config: dict = {}
        self.strategy = None
        self.db = None  # DatabaseManager
        self.exchange: Optional[BaseExchange] = None  # crypto
        self.forex_exchange: Optional[BaseExchange] = None  # forex (MT5)
        self.telegram: Optional[TelegramBot] = None
        self.journal: Optional[TradeJournal] = None
        self.order_manager: Optional[OrderManager] = None
        self.position_manager: Optional[PositionManager] = None
        self.approval_handler: Optional[ApprovalHandler] = None
        self.pair_fetcher: Optional[PairFetcher] = None
        self.signal_tracker = None
        self.dashboard_server = None

        self._running = False
        self._scan_count = 0
        # Per-pair signal cooldown: {pair: last_signal_timestamp}
        self._signal_cooldowns: dict[str, float] = {}
        # Per-symbol locks for auto-trade race prevention
        self._autotrade_locks: dict[str, asyncio.Lock] = {}
        # Per-pair last signal levels: {pair: {"entry": float, "sl": float, "tp": list, "time": float}}
        self._last_signal_levels: dict[str, list] = {}
        
        # Active trade setups from analysis loop (monitored for entry zone hits)
        self._active_setups: dict[str, TradeSetup] = {}
        self._setup_lock = asyncio.Lock()

        # AI Stateful Memory: {pair: "saved note"}
        self.ai_memory: dict[str, str] = {}
        self.ai_memory_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "ai_memory.json")
        self._init_ai_memory()

        # No-setup cooldown: {(pair, hierarchy_ltf): timestamp} — skip rescanning if AI
        # recently said "no setup" for this pair+hierarchy combo.
        self._no_setup_cooldowns: dict[tuple[str, str], float] = {}

        # Zone fingerprint dedup: {fingerprint: timestamp} — aligned with backtest
        # Prevents re-trading the exact same zone (same price band)
        # Expiry: ~6 days (backtest uses 150 calls ≈ 6.25 days)
        self._used_zones: dict[str, float] = {}

    def _init_ai_memory(self):
        """Loads the saved AI memory from disk to persist long-term state/notes."""
        if os.path.exists(self.ai_memory_file):
            try:
                with open(self.ai_memory_file, "r") as f:
                    self.ai_memory = json.load(f)
            except Exception as e:
                logger.error("Failed to load AI Memory: %s", e)
                
    def _save_ai_memory(self):
        """Persists the AI memory to disk."""
        try:
            os.makedirs(os.path.dirname(self.ai_memory_file), exist_ok=True)
            with open(self.ai_memory_file, "w") as f:
                json.dump(self.ai_memory, f, indent=2)
        except Exception as e:
            logger.error("Failed to save AI Memory: %s", e)

    # ── Setup conversion helpers ──────────────────────────────────────────

    def _signal_to_setup(
        self, signal: Signal, hierarchy: dict, market_type: str,
    ) -> TradeSetup:
        """Convert a Signal to a TradeSetup with entry zone."""
        now = time.time()
        # Hierarchy-based expiry: HTF setups need more time for price to reach zone
        tf_key = f"{hierarchy['htf']}/{hierarchy['mtf']}/{hierarchy['ltf']}"
        expiry_map = self.config.get("setup_expiry_by_tf", {})
        if tf_key in expiry_map:
            expiry = int(expiry_map[tf_key])
        elif self.config.get("setup_expiry_seconds"):
            expiry = int(self.config["setup_expiry_seconds"])
        else:
            expiry = SETUP_EXPIRY_FOREX if market_type == "forex" else SETUP_EXPIRY_CRYPTO

        # Entry zone: buffer around entry_price (NOT the OB/FVG zone).
        # OB/FVG zone boundaries stay in metadata for reference, but entry
        # depth adjustments (0.25 displacement, 0.75 FVG) can place the entry
        # outside the structural zone, so we always derive from entry_price.
        buffer_pct = (
            self.config.get("entry_zone_buffer_pct_forex", ZONE_BUFFER_PCT_FOREX)
            if market_type == "forex"
            else self.config.get("entry_zone_buffer_pct", ZONE_BUFFER_PCT_CRYPTO)
        )
        zone_low, zone_high = derive_entry_zone(
            signal.entry_price, signal.stop_loss, signal.direction,
            market_type, buffer_pct,
        )

        setup_id = f"{signal.pair}_{signal.direction}_{signal.strategy_name}_{int(now)}"

        return TradeSetup(
            pair=signal.pair,
            market_type=market_type,
            setup_id=setup_id,
            direction=signal.direction,
            entry_zone_low=zone_low,
            entry_zone_high=zone_high,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            risk_reward=signal.risk_reward,
            confidence_score=signal.confidence_score,
            strategy_name=signal.strategy_name,
            trigger_reason=signal.trigger_reason,
            timeframe=signal.timeframe,
            scan_htf=hierarchy["htf"],
            scan_mtf=hierarchy["mtf"],
            scan_ltf=hierarchy["ltf"],
            ai_analysis=signal.ai_analysis,
            confidence_breakdown=signal.confidence_breakdown,
            metadata={**dict(signal.metadata), "limit_watch": True},
            limit_entry_price=signal.limit_entry_price,
            limit_stop_loss=signal.limit_stop_loss,
            limit_take_profit=signal.limit_take_profit,
            limit_reason=signal.limit_reason,
            analysis_timestamp=now,
            expiry_timestamp=now + expiry,
        )

    def _setup_to_signal(self, setup: TradeSetup, current_price: float) -> Optional[Signal]:
        """Convert a triggered TradeSetup back to Signal for notification.
        
        Returns None if the shifted entry invalidates the setup (e.g., SL too tight).
        """
        metadata = dict(setup.metadata)
        metadata["scan_hierarchy"] = setup.scan_ltf
        metadata["scan_htf"] = setup.scan_htf
        metadata["scan_mtf"] = setup.scan_mtf
        metadata["scan_ltf"] = setup.scan_ltf
        metadata["setup_id"] = setup.setup_id
        metadata["entry_zone"] = [setup.entry_zone_low, setup.entry_zone_high]
        metadata["monitored_entry"] = True

        # Re-validate TP1 after entry shift (current_price ≠ original entry)
        tps = list(setup.take_profit) if setup.take_profit else []
        rr = setup.risk_reward
        if tps and setup.stop_loss:
            new_risk = abs(current_price - setup.stop_loss)
            if new_risk > 0:
                # 1. Enforce minimum SL distance (0.5% default, 1.0% for displacement_ob)
                min_sl_pct = 0.010 if setup.strategy_name == "PA (displacement_ob)" else 0.005
                if new_risk / current_price < min_sl_pct:
                    logger.debug("Monitored setup %s rejected: SL distance %.2f%% < %.1f%%", 
                                 setup.pair, (new_risk / current_price) * 100, min_sl_pct * 100)
                    return None

                # 2. Re-cap TP1, TP_mid, TP_final based on new entry
                # 3-TP: tps = [TP1, TP_mid, TP_final] — TP_mid fixed at tp_mid_cap_r (1.5R)
                # 2-TP: tps = [TP1, TP2] — legacy
                is_long = setup.direction == "long"
                is_3tp_setup = len(tps) >= 3
                tp1_max_r = self.config.get("tp1_cap_r", 0.8)
                tp_mid_cap_r = self.config.get("tp_mid_cap_r", 1.5)
                tp_final_max_r = self.config.get("tp2_cap_r", 2.5)  # tp2_cap_r = TP_final cap
                d = 1 if is_long else -1

                # TP1 cap (max 0.8R)
                raw_tp1 = tps[0]
                tp1_capped = current_price + new_risk * tp1_max_r * d
                tps[0] = round(min(raw_tp1, tp1_capped) if is_long else max(raw_tp1, tp1_capped), 8)

                if is_3tp_setup:
                    # TP_mid: FIXED at tp_mid_cap_r (1.5R) — recompute from new entry
                    tps[1] = round(current_price + new_risk * tp_mid_cap_r * d, 8)
                    # TP_final: cap at tp_final_max_r (2.5R)
                    raw_tp_final = tps[2]
                    tp_final_capped = current_price + new_risk * tp_final_max_r * d
                    tps[2] = round(min(raw_tp_final, tp_final_capped) if is_long else max(raw_tp_final, tp_final_capped), 8)
                elif len(tps) > 1:
                    # Legacy 2-TP: cap tps[1] = TP2 at tp_final_max_r
                    raw_tp2 = tps[1]
                    tp2_capped = current_price + new_risk * tp_final_max_r * d
                    tps[1] = round(min(raw_tp2, tp2_capped) if is_long else max(raw_tp2, tp2_capped), 8)

                # 3. Collapse TP1 if necessary (preserves TP_mid + TP_final)
                new_tps, collapsed = collapse_tp1(setup.direction, current_price, tps, risk=new_risk)
                if collapsed:
                    tps = new_tps

                # Recalculate RR from FINAL TP (TP_final in 3-TP, TP2 in 2-TP)
                if tps:
                    rr = round(abs(tps[-1] - current_price) / new_risk, 2)
                logger.debug("TP re-capped after entry shift: %s %s → %s (RR %.2f)",
                            setup.pair, setup.take_profit, tps, rr)

        return Signal(
            pair=setup.pair,
            direction=setup.direction,
            entry_price=current_price,
            stop_loss=setup.stop_loss,
            take_profit=tps,
            risk_reward=rr,
            confidence_score=setup.confidence_score,
            confidence_breakdown=setup.confidence_breakdown,
            strategy_name=setup.strategy_name,
            trigger_reason=setup.trigger_reason,
            timeframe=setup.timeframe,
            timestamp=datetime.now(timezone.utc),
            metadata=metadata,
            limit_entry_price=setup.limit_entry_price,
            limit_stop_loss=setup.limit_stop_loss,
            limit_take_profit=setup.limit_take_profit,
            limit_reason=setup.limit_reason,
            ai_analysis=setup.ai_analysis,
        )

    def _remove_superseded_setups(self, new_setup: TradeSetup) -> None:
        """Remove old setups superseded by a new analysis for same pair+direction.

        Must be called while holding self._setup_lock.
        """
        to_remove = [
            sid for sid, existing in self._active_setups.items()
            if (existing.pair == new_setup.pair
                and existing.direction == new_setup.direction
                and not existing.notified)
        ]
        for sid in to_remove:
            old = self._active_setups[sid]
            logger.info(
                "Superseding setup %s %s %s (score=%d) → new score=%d",
                old.pair, old.direction, old.strategy_name,
                old.confidence_score, new_setup.confidence_score,
            )
            del self._active_setups[sid]

    def _load_configs(self) -> None:
        """Load all configuration files + overlay environment variables."""
        self.config = load_json_config(self.config_path)
        self.pairs_config = load_json_config(self.pairs_path)
        self.risk_config = load_json_config(self.risk_path)

        # Environment variable overlay — Railway env vars override config.json
        _env_map = {
            "TELEGRAM_BOT_TOKEN": ("telegram", "bot_token"),
            "TELEGRAM_CHAT_ID": ("telegram", "chat_id"),
            "GROK_API_KEY": ("ai", "grok_api_key"),
            "DEEPSEEK_API_KEY": ("ai", "deepseek_api_key"),
            "AI_PROVIDER": ("ai", "provider"),
            "AI_MODEL": ("ai", "model"),
            "AI_ENABLED": ("ai", "enabled"),
            "AI_API_KEY": ("ai", "api_key"),
            "DECISION_MODE": ("decision_mode",),
            "FOREX_API_KEY": ("markets", "forex", "api_key"),
            "TWELVEDATA_API_KEY": ("markets", "forex", "api_key"),
            "DATABASE_URL": ("database_url",),
        }
        for env_key, path_parts in _env_map.items():
            val = os.environ.get(env_key, "")
            if not val:
                continue
            # Type coercion
            if env_key == "TELEGRAM_CHAT_ID":
                try:
                    val = int(val)
                except ValueError:
                    continue
            if env_key == "AI_ENABLED":
                val = val.lower() in ("true", "1", "yes")
            # Navigate/create nested dict
            target = self.config
            for part in path_parts[:-1]:
                if part not in target or not isinstance(target[part], dict):
                    target[part] = {}
                target = target[part]
            target[path_parts[-1]] = val

        # ACTIVE_CONCEPTS env var override (comma-separated)
        _ac_env = os.environ.get("ACTIVE_CONCEPTS", "")
        if _ac_env:
            self.config["active_concepts"] = [c.strip() for c in _ac_env.split(",") if c.strip()]
            logger.info("active_concepts from env: %s", self.config["active_concepts"])

        logger.info("Configs loaded — decision_mode=%s", self.config.get("decision_mode", "pa_engine"))

    async def _init_exchange(self) -> None:
        """Initialize exchange connections (crypto + forex)."""
        markets = self.config.get("markets", {})

        # Crypto exchange (CCXT)
        crypto_config = markets.get("crypto", {})
        if crypto_config.get("enabled", True):
            from exchange.ccxt_exchange import CCXTExchange

            exchange_id = crypto_config.get("default_exchange", "binance")
            self.exchange = CCXTExchange(exchange_id=exchange_id)
            connected = await self.exchange.connect()

            if not connected:
                logger.error("Failed to connect to crypto exchange")
                self.exchange = None

        # Forex exchange (Twelve Data REST API)
        forex_config = markets.get("forex", {})
        if forex_config.get("enabled", False):
            try:
                from exchange.twelvedata_exchange import TwelveDataExchange

                self.forex_exchange = TwelveDataExchange(config=forex_config)
                connected = await self.forex_exchange.connect()

                if not connected:
                    logger.error("Failed to connect to Twelve Data")
                    self.forex_exchange = None
                else:
                    logger.info("Twelve Data forex exchange connected")
            except ImportError:
                logger.warning("aiohttp not installed — forex disabled")
                self.forex_exchange = None
            except Exception as e:
                logger.error("Twelve Data init failed: %s", e)
                self.forex_exchange = None

    async def _init_telegram(self) -> None:
        """Initialize the Telegram bot."""
        tg_config = self.config.get("telegram", {})
        token = tg_config.get("bot_token", "")
        chat_id = tg_config.get("chat_id", 0)

        if not token or not chat_id:
            logger.warning("Telegram not configured (missing token/chat_id)")
            return

        self.approval_handler = ApprovalHandler(
            order_manager=self.order_manager,
            position_manager=self.position_manager,
            journal=self.journal,
            timeout_minutes=tg_config.get("approval_timeout_minutes", 30),
        )

        self.telegram = TelegramBot(
            token=token,
            chat_id=chat_id,
            approval_handler=self.approval_handler,
            exchange=self.exchange,
            journal=self.journal,
            scanner=self,
            config=self.config,
        )

        await self.telegram.start()

    def _init_execution(self) -> None:
        """Initialize execution components."""
        self.journal = TradeJournal(db=self.db)

        if self.exchange:
            # Notifier that sends to Telegram
            async def _notify(msg):
                if self.telegram:
                    await self.telegram.send_message(msg)

            self.order_manager = OrderManager(
                exchange=self.exchange,
                journal=self.journal,
                notifier=_notify,
            )

            self.position_manager = PositionManager(
                exchange=self.exchange,
                risk_config=self.risk_config,
                journal=self.journal,
                notifier=_notify,
                db=self.db,
            )

    def _get_pairs(self) -> list[tuple[str, str]]:
        """Get list of (pair, market_type) tuples to scan."""
        pairs: list[tuple[str, str]] = []

        if self.exchange:
            for p in self.pairs_config.get("crypto", []):
                pairs.append((p, "crypto"))
            for p in self.pairs_config.get("stocks", []):
                pairs.append((p, "stocks"))

        if self.forex_exchange:
            for p in self.pairs_config.get("forex", []):
                pairs.append((p, "forex"))

        # Fallback: if no exchange, still load crypto pairs
        if not pairs:
            for p in self.pairs_config.get("crypto", []):
                pairs.append((p, "crypto"))

        return pairs

    def _get_exchange_for(self, market_type: str):
        """Return the correct exchange for a market type."""
        if market_type == "forex":
            return self.forex_exchange
        return self.exchange

    @staticmethod
    def _sr_proximity_filter(signal, df_dict: dict, config: dict):
        """Post-filter: reject or penalize signals trading against nearby S/R.

        SHORT at strong support → reject (support trap)
        LONG at strong resistance → reject (resistance trap)

        Uses ATR-based proximity: if entry is within 1.0x ATR of a strong S/R
        level in the opposing direction, the signal is killed.

        Returns:
            signal if OK, None if rejected.
        """
        if signal is None:
            return None

        try:
            from core import order_block, sr_channels

            entry = signal.entry_price
            direction = signal.direction  # "long" or "short"

            # Collect S/R levels from all timeframes
            sr_levels = []  # (price, type, source)
            tf_keys = list(df_dict.keys())

            for tf_key in tf_keys:
                df = df_dict.get(tf_key)
                if df is None or df.empty:
                    continue

                # SR Channels
                try:
                    channels = sr_channels.get_sr_channels(
                        df, prd=10, channel_w_pct=5.0, max_channels=6, min_strength=2,
                    )
                    for ch in channels:
                        sr_levels.append((ch["center"], ch.get("strength", 1), tf_key))
                except Exception:
                    pass

                # OBs as S/R
                try:
                    obs = order_block.get_active_obs(df, lookback=150)
                    for ob in obs[:4]:
                        price = ob["bottom"] if ob["direction"] == 1 else ob["top"]
                        sr_levels.append((price, ob.get("strength", 0.5), tf_key))
                except Exception:
                    pass

            if not sr_levels:
                return signal

            # Calculate ATR from LTF for proximity threshold
            ltf_key = tf_keys[-1] if tf_keys else None
            ltf_df = df_dict.get(ltf_key) if ltf_key else None
            if ltf_df is None or len(ltf_df) < 15:
                return signal

            atr = float(
                (ltf_df["high"] - ltf_df["low"]).rolling(14).mean().iloc[-1]
            )
            if atr <= 0:
                return signal

            proximity_threshold = atr * 1.0  # 1x ATR

            # Check: SHORT near strong support → reject (only strong S/R)
            if direction == "short":
                for price, strength, tf in sr_levels:
                    if price < entry and (entry - price) < proximity_threshold:
                        if strength >= 3:
                            logger.info(
                                "[SR-FILTER] %s SHORT rejected: entry %.4f is %.2f%% "
                                "above support %.4f (%s, str=%s) — within 1x ATR",
                                signal.pair, entry, (entry - price) / entry * 100,
                                price, tf, strength,
                            )
                            return None

            # Check: LONG near strong resistance → reject (only strong S/R)
            if direction == "long":
                for price, strength, tf in sr_levels:
                    if price > entry and (price - entry) < proximity_threshold:
                        if strength >= 3:
                            logger.info(
                                "[SR-FILTER] %s LONG rejected: entry %.4f is %.2f%% "
                                "below resistance %.4f (%s, str=%s) — within 1x ATR",
                                signal.pair, entry, (price - entry) / entry * 100,
                                price, tf, strength,
                            )
                            return None

            return signal

        except Exception as e:
            logger.debug("SR proximity filter error: %s", e)
            return signal  # fail-open: don't block on error

    @staticmethod
    def _chase_entry_filter(signal, df_dict: dict, config: dict):
        """Post-filter: reject signals where entry is far from nearest structural zone.

        LONG entry far above demand (OBs + supports) → chasing a rally → reject
        SHORT entry far below supply (OBs + resistances) → chasing a dump → reject

        Threshold: 1.5x ATR from the nearest supporting zone.
        Fail-open: if no zones found or error, allow signal through.
        """
        if signal is None:
            return None

        try:
            from core import order_block, sr_channels

            entry = signal.entry_price
            direction = signal.direction

            # Collect demand/supply zones from all timeframes
            demand_levels = []   # support LONG (below entry)
            supply_levels = []   # support SHORT (above entry)

            tf_keys = list(df_dict.keys())

            for tf_key in tf_keys:
                df = df_dict.get(tf_key)
                if df is None or df.empty:
                    continue

                # Order Blocks — most precise zones
                try:
                    obs = order_block.get_active_obs(df, lookback=150)
                    for ob in obs[:6]:
                        if ob["direction"] == 1:  # bullish OB = demand
                            demand_levels.append(ob["top"])
                        else:  # bearish OB = supply
                            supply_levels.append(ob["bottom"])
                except Exception:
                    pass

                # SR Channels — classify by position relative to entry
                try:
                    channels = sr_channels.get_sr_channels(
                        df, prd=10, channel_w_pct=5.0, max_channels=6, min_strength=2,
                    )
                    for ch in channels:
                        center = ch["center"]
                        if center < entry:
                            demand_levels.append(center)
                        else:
                            supply_levels.append(center)
                except Exception:
                    pass

            # Calculate ATR from LTF
            ltf_key = tf_keys[-1] if tf_keys else None
            ltf_df = df_dict.get(ltf_key) if ltf_key else None
            if ltf_df is None or len(ltf_df) < 15:
                return signal

            atr = float(
                (ltf_df["high"] - ltf_df["low"]).rolling(14).mean().iloc[-1]
            )
            if atr <= 0:
                return signal

            chase_threshold = atr * 1.0

            if direction == "long" and demand_levels:
                demands_below = [d for d in demand_levels if d < entry]
                if demands_below:
                    nearest_demand = max(demands_below)
                    distance = entry - nearest_demand
                    if distance > chase_threshold:
                        logger.info(
                            "[CHASE-FILTER] %s LONG rejected: entry %.4f is %.1f ATR "
                            "(%.2f%%) above nearest demand %.4f — chasing rally",
                            signal.pair, entry, distance / atr,
                            distance / entry * 100, nearest_demand,
                        )
                        return None

            elif direction == "short" and supply_levels:
                supplies_above = [s for s in supply_levels if s > entry]
                if supplies_above:
                    nearest_supply = min(supplies_above)
                    distance = nearest_supply - entry
                    if distance > chase_threshold:
                        logger.info(
                            "[CHASE-FILTER] %s SHORT rejected: entry %.4f is %.1f ATR "
                            "(%.2f%%) below nearest supply %.4f — chasing dump",
                            signal.pair, entry, distance / atr,
                            distance / entry * 100, nearest_supply,
                        )
                        return None

            return signal

        except Exception as e:
            logger.debug("Chase entry filter error: %s", e)
            return signal  # fail-open

    @staticmethod
    def _mtf_trend_filter(signal, df_dict: dict, config: dict):
        """Post-filter: reject 15m signals that conflict with MTF (1h) trend.

        15m timeframe is noisy — require 1h trend alignment.
        """
        if signal is None:
            return signal

        if signal.timeframe != "15m":
            return signal

        # Find 1h dataframe in df_dict
        mtf_df = df_dict.get("1h")
        if mtf_df is None or mtf_df.empty:
            return signal

        if "trend" not in mtf_df.columns:
            return signal

        mtf_trend = int(mtf_df["trend"].iloc[-1])
        if mtf_trend == 0:
            return signal  # ranging — allow

        if signal.direction == "long" and mtf_trend < 0:
            logger.info(
                "[MTF-FILTER] %s 15m LONG rejected: 1h trend is bearish",
                signal.pair,
            )
            return None

        if signal.direction == "short" and mtf_trend > 0:
            logger.info(
                "[MTF-FILTER] %s 15m SHORT rejected: 1h trend is bullish",
                signal.pair,
            )
            return None

        return signal

    def _post_filters(self, signal, df_dict: dict, config: dict):
        """Chain all post-analysis signal filters.

        NOTE: SR proximity, chase entry, and MTF trend filters are DISABLED.
        These filters exist only in live, not in backtest — they killed most
        signals while PA Engine already handles trend/counter-trend scoring.
        Keeping them here (commented) for reference in case we want to re-enable.
        """
        # signal = self._sr_proximity_filter(signal, df_dict, config)
        # signal = self._chase_entry_filter(signal, df_dict, config)
        # signal = self._mtf_trend_filter(signal, df_dict, config)
        return signal

    async def scan_pair(
        self,
        pair: str,
        tf_hierarchy: dict | None = None,
        df_dict: dict | None = None,
        force_entry: bool = False,
        market_type: str | None = None,
        cached_btc_df=None,
    ) -> Optional[Signal]:
        """Scan a single pair for trading signals.

        Args:
            pair: Trading pair (e.g. "BTC/USDT")
            tf_hierarchy: Optional {"htf": "4h", "mtf": "1h", "ltf": "15m"} override.
                          If None, uses config defaults.
            df_dict: Optional pre-fetched OHLCV data. If None, fetches from exchange.
            force_entry: If True, bypass R:R filters (for /analyze display).
            market_type: "crypto" or "forex". If None, auto-detect from exchange.

        Returns:
            Signal if found, None otherwise.
        """
        # Use correct exchange for market type (crypto → Bitget, forex → TwelveData)
        pair_exchange = self._get_exchange_for(market_type) if market_type else self.exchange
        if not pair_exchange:
            logger.warning("No %s exchange connected for %s", market_type or "crypto", pair)
            return None

        # Determine TF hierarchy
        if tf_hierarchy:
            htf = tf_hierarchy["htf"]
            mtf = tf_hierarchy["mtf"]
            ltf = tf_hierarchy["ltf"]
        else:
            tf_config = self.config.get("timeframes", {})
            htf = tf_config.get("htf", "4h")
            mtf = tf_config.get("mtf", "1h")
            ltf = tf_config.get("ltf", "15m")

        # Fetch data if not provided — build from 15m (consistent with backtest)
        if df_dict is None:
            try:
                from backtest.system_backtester import resample_ohlcv
                raw_15m = await pair_exchange.get_ohlcv(pair, "15m")
                if raw_15m.index.tz is None:
                    raw_15m = raw_15m.copy()
                    raw_15m.index = raw_15m.index.tz_localize("UTC")
                df_dict = {
                    "15m": raw_15m,
                    "1h": resample_ohlcv(raw_15m, "1h"),
                    "4h": resample_ohlcv(raw_15m, "4h"),
                }
            except Exception as e:
                logger.error("Failed to fetch data for %s: %s", pair, e)
                return None
        else:
            # Build df_dict from pre-fetched data for this hierarchy
            # Keep sub-LTF if available (matchers need it for DOL targets)
            _sub_ltf_map = {"4h": "1h", "1h": "15m", "15m": "5m", "30m": "15m"}
            sub_ltf = _sub_ltf_map.get(ltf)
            filtered = {
                htf: df_dict.get(htf),
                mtf: df_dict.get(mtf),
                ltf: df_dict.get(ltf),
            }
            if sub_ltf and sub_ltf not in filtered:
                sub_ltf_data = df_dict.get(sub_ltf)
                if sub_ltf_data is not None:
                    filtered[sub_ltf] = sub_ltf_data
            df_dict = filtered
            # Check all core TFs are available
            if any(df_dict.get(tf) is None for tf in [htf, mtf, ltf]):
                logger.debug("Missing TF data for %s hierarchy %s/%s/%s", pair, htf, mtf, ltf)
                return None

        # Parity fingerprint — one line per TF in this hierarchy, no-op unless PARITY_LOG=1
        if _PARITY_LOG_ENABLED:
            for _tf in (htf, mtf, ltf):
                _parity_bar(pair, _tf, df_dict.get(_tf))

        # Get account state — use cached version from scan loop if available
        account_state = getattr(self, "_cached_account_state", None)
        if account_state is None:
            try:
                if self.exchange:
                    balance = await self.exchange.get_balance()
                    positions = await self.exchange.get_open_positions()
                    daily_pnl = 0.0
                    if self.journal:
                        stats = await self.journal.get_daily_stats()
                        daily_pnl = stats.get("total_pnl", 0)
                        balance_total = balance.get("total", 1)
                        daily_pnl = (daily_pnl / balance_total * 100) if balance_total > 0 else 0
                    account_state = {
                        "balance": balance.get("total", 0),
                        "open_trades": len(positions),
                        "daily_pnl_pct": daily_pnl,
                        "drawdown_pct": 0.0,
                    }
            except Exception as e:
                logger.debug("Account state fetch failed: %s", e)

        # Override config timeframes
        config = dict(self.config)
        config["current_pair"] = pair
        config["timeframes"] = {"htf": htf, "mtf": mtf, "ltf": ltf}
        if market_type:
            config["market_type"] = market_type
        elif self.exchange:
            config["market_type"] = getattr(self.exchange, "exchange_type", "crypto")
        else:
            config["market_type"] = "crypto"

        # Derivatives data (funding_rate, OI) skipped — not used by PA Engine
        # and adds 3 extra API calls per pair per scan cycle.
        # Re-enable when strategies actually use this data.
        config["funding_rate"] = None
        config["funding_rate_history"] = None
        config["oi_history"] = None

        # ── PA Engine (deterministic rules) ─────────────────────────────
        decision_mode = self.config.get("decision_mode", "pa_engine")
        logger.debug("[%s] decision_mode=%s", pair, decision_mode)
        if decision_mode == "pa_engine":
            from core.signal_engine import run_core_analysis, Signal
            from core.pa_engine import PAEngine
            from core.risk_manager import validate_trade

            for tf_key, tf_df in df_dict.items():
                run_core_analysis(tf_df, timeframe=tf_key)

            # BTC 4H for correlation scoring (crypto only)
            # BTC uses its own 4H trend — no longer excluded
            btc_df = None
            pair_norm = pair.replace("/", "").upper()
            if config.get("market_type") == "crypto":
                if pair_norm in ("BTCUSDT", "BTCUSD"):
                    # BTC uses its own HTF data as btc_df
                    htf_key = config.get("timeframes", {}).get("htf", "4h")
                    if htf_key in df_dict and df_dict[htf_key] is not None:
                        btc_df = df_dict[htf_key]
                elif cached_btc_df is not None:
                    btc_df = cached_btc_df
                else:
                    try:
                        from backtest.system_backtester import resample_ohlcv as _resample
                        btc_15m = await self.exchange.get_ohlcv("BTC/USDT", "15m")
                        if btc_15m is not None and not btc_15m.empty:
                            if btc_15m.index.tz is None:
                                btc_15m = btc_15m.copy()
                                btc_15m.index = btc_15m.index.tz_localize("UTC")
                            btc_4h = _resample(btc_15m, "4h")
                            run_core_analysis(btc_4h, swing_length=5, timeframe="4h")
                            btc_df = btc_4h
                    except Exception as _btc_err:
                        logger.warning("BTC 4H fetch failed for %s: %s (btc_df=None, penalty will apply)", pair, _btc_err)

            pa_engine = PAEngine(config, self.risk_config)
            pa_result = pa_engine.scan(df_dict, pair, config.get("market_type", "crypto"), btc_df=btc_df, force=force_entry)

            # Save filtered (near-miss) setups to DB for analysis (with dedup)
            if pa_result.filtered_matches:
                for fm in pa_result.filtered_matches:
                    # Enrich metadata with scan-level context
                    _fm_meta = dict(fm.metadata) if fm.metadata else {}
                    _fm_meta.setdefault("scan_htf", htf)
                    _fm_meta.setdefault("scan_mtf", mtf)
                    _fm_meta.setdefault("scan_ltf", ltf)
                    _fm_meta.setdefault("scan_hierarchy", f"{htf}/{mtf}/{ltf}")
                    if btc_df is not None and "trend" in btc_df.columns and len(btc_df) > 0:
                        _fm_meta.setdefault("btc_trend", int(btc_df["trend"].iloc[-1]))
                    # Zone info from primary_zone if available
                    if hasattr(fm, "primary_zone") and fm.primary_zone:
                        _fm_meta.setdefault("zone_top", float(fm.primary_zone.top))
                        _fm_meta.setdefault("zone_bottom", float(fm.primary_zone.bottom))
                        _fm_meta.setdefault("zone_age", fm.primary_zone.age)
                        _fm_meta.setdefault("zone_tf", fm.primary_zone.timeframe)
                    await self._save_filtered_signal(
                        fm.pair, fm.concept, fm.direction, fm.score,
                        fm.risk_reward, fm.entry_price, fm.stop_loss,
                        fm.take_profit, fm.reason, fm.confirmation,
                        fm.timeframe, _fm_meta,
                    )

            if pa_result.best_match:
                match = pa_result.best_match

                # Route 1h/4h LTF signals to near-misses (observation only)
                # Exception 1: 4h concepts in _4h_trade_concepts allowed through (eg fvg_retrace: 62% TP2, +18.6R)
                # Exception 2: pair in _1h_trade_pairs → ALL concepts allowed on 1h ltf
                #              (CL/USDT: 10 near-miss 1h → 6 TP2, 0 SL, +12.72R avg +1.27R)
                # Exception 3: pair+concept in _1h_trade_combos → specific concept on 1h ltf
                #              (TSLA/USDT: sweep_mss 4/4 TP2 +7.72R; NVDA/USDT: ifvg_entry 3/6 TP2 +5.36R)
                # Exception 4: pair+concept in _4h_trade_combos → specific concept on 4h ltf
                #              (LINK/USDT: breaker_block 7/7 TP2 +13.58R near-miss data)
                _4h_whitelist = self.config.get("_4h_trade_concepts", [])
                _4h_trade_combos = self.config.get("_4h_trade_combos", {})
                _1h_trade_pairs = self.config.get("_1h_trade_pairs", [])
                _1h_trade_combos = self.config.get("_1h_trade_combos", {})
                _1h_pair_ok = (ltf == "1h" and pair in _1h_trade_pairs)
                _1h_combo_ok = (
                    ltf == "1h"
                    and pair in _1h_trade_combos
                    and match.concept_name in _1h_trade_combos.get(pair, [])
                )
                _1h_trade_ok = _1h_pair_ok or _1h_combo_ok
                _4h_concept_ok = (ltf == "4h" and match.concept_name in _4h_whitelist)
                _4h_combo_ok = (
                    ltf == "4h"
                    and pair in _4h_trade_combos
                    and match.concept_name in _4h_trade_combos.get(pair, [])
                )
                _4h_trade_ok = _4h_concept_ok or _4h_combo_ok
                if ltf in ("1h", "4h") and not (_4h_trade_ok or _1h_trade_ok):
                    _obs_meta = dict(match.metadata) if match.metadata else {}
                    _obs_meta.setdefault("scan_htf", htf)
                    _obs_meta.setdefault("scan_mtf", mtf)
                    _obs_meta.setdefault("scan_ltf", ltf)
                    _obs_meta.setdefault("scan_hierarchy", f"{htf}/{mtf}/{ltf}")
                    if btc_df is not None and "trend" in btc_df.columns and len(btc_df) > 0:
                        _obs_meta.setdefault("btc_trend", int(btc_df["trend"].iloc[-1]))
                    if hasattr(match, "primary_zone") and match.primary_zone:
                        _obs_meta.setdefault("zone_top", float(match.primary_zone.top))
                        _obs_meta.setdefault("zone_bottom", float(match.primary_zone.bottom))
                        _obs_meta.setdefault("zone_age", match.primary_zone.age)
                        _obs_meta.setdefault("zone_tf", match.primary_zone.timeframe)
                    await self._save_filtered_signal(
                        pair, match.concept_name, match.direction, match.total_score,
                        match.risk_reward, match.entry_price, match.stop_loss,
                        match.take_profit, f"{ltf}_observation|{match.trigger_reason}",
                        match.confirmation_type, ltf, _obs_meta,
                    )
                    logger.info(
                        "%s_OBSERVATION: %s %s %s score=%d rr=%.2f (routed to near-miss)",
                        ltf.upper(), pair, match.concept_name, match.direction,
                        match.total_score, match.risk_reward,
                    )
                    return None

                signal = Signal(
                    pair=pair,
                    direction=match.direction,
                    entry_price=match.entry_price,
                    stop_loss=match.stop_loss,
                    take_profit=match.take_profit,
                    risk_reward=match.risk_reward,
                    confidence_score=match.total_score,
                    confidence_breakdown=match.metadata.get("score_breakdown", {}),
                    strategy_name=f"PA ({match.concept_name})",
                    trigger_reason=match.trigger_reason,
                    timeframe=ltf,
                    timestamp=datetime.now(timezone.utc),
                    metadata={
                        "pa_engine": True,
                        "concept": match.concept_name,
                        "confirmation": match.confirmation_type,
                        "confluence_count": len(match.confluence_zones),
                        "zone_top": match.primary_zone.top,
                        "zone_bottom": match.primary_zone.bottom,
                        "bias_alignment": match.metadata.get("bias_alignment", 0),
                        "market_entry": match.metadata.get("market_entry", False),
                        "scan_htf": htf,
                        "scan_mtf": mtf,
                        "scan_ltf": ltf,
                        "shadow": match.metadata.get("shadow"),
                    },
                )

                # Risk gate: validate_trade (max open trades, daily loss, drawdown)
                # Skip in signal_only mode — no real trades, just notifications
                # Use weighted RR from PA Engine (synthetic TP to match)
                is_signal_only = self.config.get("mode") == "signal_only"
                if account_state and not force_entry and not is_signal_only:
                    risk = abs(signal.entry_price - signal.stop_loss)
                    if risk > 0 and signal.risk_reward > 0:
                        if signal.direction == "long":
                            tp_for_gate = signal.entry_price + risk * signal.risk_reward
                        else:
                            tp_for_gate = signal.entry_price - risk * signal.risk_reward
                    else:
                        tp_for_gate = signal.take_profit[-1] if signal.take_profit else signal.entry_price
                    tv = validate_trade(
                        entry_price=signal.entry_price,
                        stop_loss=signal.stop_loss,
                        take_profit=tp_for_gate,
                        account_balance=account_state.get("balance", 0),
                        open_trades=account_state.get("open_trades", 0),
                        daily_pnl_pct=account_state.get("daily_pnl_pct", 0),
                        current_drawdown_pct=account_state.get("drawdown_pct", 0),
                        risk_config=self.risk_config or {},
                        leverage=(self.risk_config or {}).get("default_leverage", 1),
                    )
                    if not tv.is_valid:
                        logger.info("[PA] %s: risk gate rejected — %s", pair, tv.rejection_reasons)
                        return None

                # Min stop distance filter (slippage protection)
                # Concept matchers already enforce ATR-based risk floors.
                # 0.15% crypto / 0.05% forex = just above spread+slippage noise.
                if not force_entry:
                    stop_dist_pct = abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100
                    min_stop_pct = 0.05 if config.get("market_type") == "forex" else 0.15
                    if stop_dist_pct < min_stop_pct:
                        logger.info("[PA] %s: stop distance %.3f%% < min %.1f%% — rejected", pair, stop_dist_pct, min_stop_pct)
                        return None

                # Optional: AI Turkish commentary after signal generated
                ai_cfg_pa = self.config.get("ai", {})
                if ai_cfg_pa.get("enabled") and ai_cfg_pa.get("commentary_only", True):
                    try:
                        from ai.llm_provider import get_provider
                        from ai.market_commentator import generate_commentary_text
                        llm = get_provider(ai_cfg_pa)
                        commentary = await generate_commentary_text(llm, pair, signal, pa_result)
                        if commentary:
                            signal.ai_analysis = {"commentary": commentary, "analysis": commentary}
                    except Exception as e:
                        logger.warning("AI commentary failed for %s: %s", pair, e)

                return self._post_filters(signal, df_dict, config)

            return None

        # Legacy strategy pipeline removed — PA Engine is sole decision maker
        return None

    async def analyze_pair(self, pair: str) -> dict:
        """Analyze a pair — dual-setup Algola-style output with chart.

        Always scans BTC 4H first, then token 4H → 1H → 15m.
        Returns up to 2 different setups with confidence scores.

        Returns:
            dict with keys: analysis_text, setups, has_setup, chart_path, df_dict
        """
        empty = {"analysis_text": "", "setups": [], "has_setup": False, "chart_path": None, "df_dict": None}

        if not self.exchange:
            empty["analysis_text"] = "\u274c Exchange bagli degil."
            return empty

        # Fixed hierarchy: always 4H → 1H → 15m
        htf, mtf, ltf = "4h", "1h", "15m"

        # 1. Fetch 15m, build 1h/4h (consistent with backtest)
        try:
            from backtest.system_backtester import resample_ohlcv
            raw_15m = await self.exchange.get_ohlcv(pair, "15m")
            if raw_15m.index.tz is None:
                raw_15m = raw_15m.copy()
                raw_15m.index = raw_15m.index.tz_localize("UTC")
            df_dict = {
                "15m": raw_15m,
                "1h": resample_ohlcv(raw_15m, "1h"),
                "4h": resample_ohlcv(raw_15m, "4h"),
            }
        except Exception as e:
            empty["analysis_text"] = f"\u274c Veri cekilemedi: {e}"
            return empty

        # 2. Run core analysis on each TF
        from core.signal_engine import run_core_analysis
        from core import market_structure, fvg_detector, order_block, liquidity
        from core.confidence_scorer import get_score_breakdown

        swing_lengths = {"4h": 5, "1h": 3, "15m": 2, "1d": 7, "1w": 10}
        for tf_name, df_tf in df_dict.items():
            sl = swing_lengths.get(tf_name, 5)
            try:
                run_core_analysis(df_tf, sl, timeframe=tf_name)
            except Exception as e:
                logger.error("Core analysis failed for %s %s: %s", pair, tf_name, e)

        # 3. Helper functions
        def _trend_str(df):
            if "trend" not in df.columns:
                return "N/A"
            t = int(df["trend"].iloc[-1])
            return {1: "BULLISH", -1: "BEARISH", 0: "RANGING"}.get(t, "N/A")

        def _trend_emoji(df):
            if "trend" not in df.columns:
                return "\u2753"
            t = int(df["trend"].iloc[-1])
            return {1: "\u2705", -1: "\u274c", 0: "\u26a0\ufe0f"}.get(t, "\u2753")

        def _trend_int(df):
            if "trend" not in df.columns:
                return 0
            return int(df["trend"].iloc[-1])

        def _fmt_price(price):
            """Smart price formatting — dynamic decimals for micro-cap coins."""
            if price >= 10000:
                return f"${price:,.0f}"
            elif price >= 100:
                return f"${price:,.1f}"
            elif price >= 1:
                return f"${price:,.2f}"
            elif price >= 0.01:
                return f"${price:,.4f}"
            elif price > 0:
                import math
                sig = -int(math.floor(math.log10(price))) + 1
                return f"${price:,.{sig}f}"
            else:
                return f"${price:,.6f}"

        htf_df = df_dict.get(htf, list(df_dict.values())[0])
        mtf_df = df_dict.get(mtf, list(df_dict.values())[1] if len(df_dict) > 1 else htf_df)
        ltf_df = df_dict.get(ltf, list(df_dict.values())[-1])

        current_price = float(ltf_df["close"].iloc[-1])
        htf_trend_int = _trend_int(htf_df)
        mtf_trend_int = _trend_int(mtf_df)
        ltf_trend_int = _trend_int(ltf_df)

        # 4. Collect supports & resistances
        supports = []  # list of {"price": float, "label": str}
        resistances = []

        # From OBs (expanded lookback)
        for search_tf, search_df in [(ltf, ltf_df), (mtf, mtf_df), (htf, htf_df)]:
            try:
                obs = order_block.get_active_obs(search_df, lookback=200)
                for ob in obs[:4]:
                    entry = {
                        "price": float(ob["bottom"] if ob["direction"] == 1 else ob["top"]),
                        "label": f"OB ({search_tf})" if ob["strength"] < 0.5 else f"OB \u26a1 ({search_tf})",
                    }
                    if ob["direction"] == 1:
                        supports.append(entry)
                    else:
                        resistances.append(entry)
            except Exception:
                pass

        # From FVGs (expanded: HTF + MTF + LTF, bigger lookback)
        for search_tf, search_df in [(ltf, ltf_df), (mtf, mtf_df), (htf, htf_df)]:
            try:
                fvgs = fvg_detector.get_active_fvgs(search_df, lookback=150)
                for fvg in fvgs[:3]:
                    mid = (fvg["bottom"] + fvg["top"]) / 2
                    entry = {"price": float(mid), "label": f"FVG ({search_tf})"}
                    if fvg["direction"] == 1:
                        supports.append(entry)
                    else:
                        resistances.append(entry)
            except Exception:
                pass

        # From LonesomeTheBlue SR Channels (HTF + MTF + LTF)
        try:
            from core.sr_channels import get_sr_channels
            for sw_tf, sw_df in [(htf, htf_df), (mtf, mtf_df), (ltf, ltf_df)]:
                channels = get_sr_channels(sw_df, prd=10, channel_w_pct=5.0, loopback=290, min_strength=1, max_channels=4)
                for ch in channels:
                    level = ch["center"]
                    # If current price is below the zone, it's resistance. If above, it's support.
                    if level > 0:
                        if level < current_price:
                            supports.append({"price": level, "label": f"SR Channel ({sw_tf})", "top": ch["top"], "bottom": ch["bottom"]})
                        else:
                            resistances.append({"price": level, "label": f"SR Channel ({sw_tf})", "top": ch["top"], "bottom": ch["bottom"]})
        except Exception as e:
            logger.error(f"SR Channels error: {e}")

        # Re-classify by PRICE relative to current price (not smc direction)
        # Fiyatın altı = Destek, Fiyatın üstü = Direnç
        all_levels = supports + resistances
        supports = []
        resistances = []
        for lv in all_levels:
            if lv["price"] < current_price:
                supports.append(lv)
            else:
                resistances.append(lv)
        # IF ATH / Price Discovery: Calculate Fibonacci Extensions if no natural levels exist
        if not resistances or not supports:
            try:
                # Find a recent major range to base Fibs on (e.g. from HTF)
                last_20_htf = htf_df.iloc[-20:]
                recent_high = float(last_20_htf["high"].max())
                recent_low = float(last_20_htf["low"].min())
                rng = recent_high - recent_low
                
                if rng > 0:
                    fib_exts = [1.272, 1.618, 2.0, 2.618]
                    if not resistances:
                        for fb in fib_exts:
                            ext_price = recent_high + (rng * (fb - 1.0))
                            if ext_price > current_price:
                                resistances.append({"price": ext_price, "label": f"Fib Ext {fb}"})
                    if not supports:
                        for fb in fib_exts:
                            ext_price = recent_low - (rng * (fb - 1.0))
                            if ext_price < current_price:
                                supports.append({"price": ext_price, "label": f"Fib Ext {fb}"})
            except Exception:
                pass
                
        # Score levels (Algola-style 0-500)
        from core.level_scorer import score_level
        for lv in supports + resistances:
            source = lv.get("label", "swing").lower()
            if "ob" in source and htf in source:
                src_type = "htf_ob"
            elif "ob" in source and mtf in source:
                src_type = "mtf_ob"
            elif "ob" in source:
                src_type = "ob"
            elif "fvg" in source:
                src_type = "fvg"
            else:
                src_type = "swing"
            if htf in source:
                score_df, tf_key = htf_df, htf
            elif mtf in source:
                score_df, tf_key = mtf_df, mtf
            else:
                score_df, tf_key = ltf_df, ltf
            lv["score"] = score_level(score_df, lv["price"], src_type, tf_key)

        # Sort by distance to current price to ensure AI sees the CLOSEST levels
        supports = _dedupe_levels(
            sorted(supports, key=lambda x: abs(current_price - x.get("price", 0)))
        )[:5]
        resistances = _dedupe_levels(
            sorted(resistances, key=lambda x: abs(current_price - x.get("price", 0)))
        )[:5]

        # Liquidity
        sellside_liq = None
        buyside_liq = None
        try:
            if "liquidity_level" in mtf_df.columns and "liquidity_pool" in mtf_df.columns:
                liq_mask = mtf_df["liquidity_pool"] != 0
                if liq_mask.any():
                    liq_rows = mtf_df.loc[liq_mask]
                    sell_rows = liq_rows[liq_rows["liquidity_pool"] == -1]
                    buy_rows = liq_rows[liq_rows["liquidity_pool"] == 1]
                    if len(sell_rows) > 0:
                        sellside_liq = float(sell_rows["liquidity_level"].iloc[-1])
                    if len(buy_rows) > 0:
                        buyside_liq = float(buy_rows["liquidity_level"].iloc[-1])
        except Exception:
            pass

        # Kill zone / Session — ONLY for Forex markets
        is_crypto = self.exchange and getattr(self.exchange, "exchange_type", "crypto") == "crypto"
        kz_text = ""
        in_kz = False
        kz_name_raw = ""
        if not is_crypto:
            try:
                if "kill_zone" in ltf_df.columns:
                    last_kz = ltf_df["kill_zone"].iloc[-1]
                    if last_kz and str(last_kz) not in ("", "0", "nan", "None"):
                        kz_map = {"asian": "Asian KZ", "london": "London KZ", "new_york": "NY KZ", "london_close": "LDN Close"}
                        kz_text = kz_map.get(str(last_kz), str(last_kz))
                        in_kz = True
                        kz_name_raw = str(last_kz)
                if "in_kill_zone" in ltf_df.columns:
                    in_kz = bool(ltf_df["in_kill_zone"].iloc[-1])
            except Exception:
                pass

        # Momentum (simple: based on last 5 candles direction)
        try:
            last5 = ltf_df["close"].iloc[-5:]
            pct_change = (last5.iloc[-1] - last5.iloc[0]) / last5.iloc[0] * 100
            if abs(pct_change) > 0.5:
                momentum = "Güçlü" if pct_change > 0 else "Güçlü (Düşüş)"
            else:
                momentum = "Zayıf"
        except Exception:
            momentum = "N/A"

        # 5. AI-First Analysis (/analyze view) — optional role
        analyze_config = dict(self.config)
        analyze_config["timeframes"] = {"htf": htf, "mtf": mtf, "ltf": ltf}
        if self.exchange:
            analyze_config["market_type"] = getattr(self.exchange, "exchange_type", "crypto")
        else:
            analyze_config["market_type"] = "crypto"

        signal = None
        has_setup = False
        score = 0
        ai_commentary = ""
        ai_score_display = ""
        setups = []  # dual-setup list for /analyze
        limit_zones = []  # pending limit entry zones

        # ── PA Engine branch: deterministic dual-setup analysis ────────
        decision_mode = self.config.get("decision_mode", "pa_engine")
        if decision_mode == "pa_engine":
            try:
                from core.signal_engine import run_core_analysis as _pa_rca, Signal
                from core.pa_engine import PAEngine

                for tf_key, tf_df in df_dict.items():
                    _pa_rca(tf_df)

                # BTC 4H for correlation (built from 15m)
                # BTC uses its own HTF data — no longer excluded
                btc_df_pa = None
                pair_norm_pa = pair.replace("/", "").upper()
                if analyze_config.get("market_type") == "crypto" and pair_norm_pa in ("BTCUSDT", "BTCUSD"):
                    htf_key_pa = analyze_config.get("timeframes", {}).get("htf", "4h")
                    if htf_key_pa in df_dict and df_dict[htf_key_pa] is not None:
                        btc_df_pa = df_dict[htf_key_pa]
                elif analyze_config.get("market_type") == "crypto" and self.exchange:
                    try:
                        from backtest.system_backtester import resample_ohlcv as _resample_pa
                        btc_15m_pa = await self.exchange.get_ohlcv("BTC/USDT", "15m")
                        if btc_15m_pa is not None and not btc_15m_pa.empty:
                            if btc_15m_pa.index.tz is None:
                                btc_15m_pa = btc_15m_pa.copy()
                                btc_15m_pa.index = btc_15m_pa.index.tz_localize("UTC")
                            btc_4h_pa = _resample_pa(btc_15m_pa, "4h")
                            _pa_rca(btc_4h_pa, swing_length=5)
                            btc_df_pa = btc_4h_pa
                    except Exception:
                        pass

                pa_engine = PAEngine(analyze_config, self.risk_config)
                pa_result = pa_engine.scan(
                    df_dict, pair,
                    analyze_config.get("market_type", "crypto"),
                    btc_df=btc_df_pa,
                    force=True,
                )

                # Take top 2 matches for dual-setup display
                top_matches = pa_result.matches[:2]

                for idx, match in enumerate(top_matches):
                    sig = Signal(
                        pair=pair,
                        direction=match.direction,
                        entry_price=match.entry_price,
                        stop_loss=match.stop_loss,
                        take_profit=match.take_profit,
                        risk_reward=match.risk_reward,
                        confidence_score=match.total_score,
                        confidence_breakdown=match.metadata.get("score_breakdown", {}),
                        strategy_name=f"PA ({match.concept_name})",
                        trigger_reason=match.trigger_reason,
                        timeframe=ltf,
                        timestamp=datetime.now(timezone.utc),
                        metadata={
                            "pa_engine": True,
                            "concept": match.concept_name,
                            "confirmation": match.confirmation_type,
                            "confluence_count": len(match.confluence_zones),
                            "setup_index": idx + 1,
                            "zone_top": match.primary_zone.top,
                            "zone_bottom": match.primary_zone.bottom,
                            "scan_htf": htf,
                            "scan_mtf": mtf,
                            "scan_ltf": ltf,
                        },
                    )

                    # AI Turkish commentary per setup
                    commentary_text = ""
                    ai_cfg_pa = self.config.get("ai", {})
                    if ai_cfg_pa.get("enabled"):
                        try:
                            from ai.llm_provider import get_provider as _pa_get_provider
                            from ai.market_commentator import generate_commentary_text as _pa_commentary
                            llm_pa = _pa_get_provider(ai_cfg_pa)
                            commentary_text = await _pa_commentary(
                                llm_pa, pair, sig, pa_result, match_override=match,
                            )
                            if commentary_text:
                                sig.ai_analysis = {"commentary": commentary_text, "analysis": commentary_text}
                        except Exception as _cmt_exc:
                            logger.debug("PA commentary failed for %s setup %d: %s", pair, idx + 1, _cmt_exc)

                    setups.append({
                        "signal": sig,
                        "confidence": match.total_score,
                        "concept_name": match.concept_name,
                        "concept_score": match.base_score,
                        "analysis": commentary_text,
                        "risk_assessment": f"R:R {match.risk_reward:.1f}, {match.confirmation_type}",
                        "red_flags": [],
                        "trigger_conditions": [match.trigger_reason] if match.trigger_reason else [],
                    })

                # Always capture limit zones for /analyze display
                limit_zones = pa_result.limit_zones

                # Promote best limit zones to KOŞULLU setups (fill remaining slots)
                if len(setups) < 2 and limit_zones:
                    for lz in limit_zones:
                        if len(setups) >= 2:
                            break
                        lz_sig = Signal(
                            pair=pair,
                            direction=lz.direction,
                            entry_price=current_price,
                            stop_loss=lz.stop_loss,
                            take_profit=lz.take_profit,
                            risk_reward=lz.risk_reward,
                            confidence_score=lz.score,
                            confidence_breakdown={},
                            strategy_name=f"PA ({lz.zone_type}_retest)",
                            trigger_reason=f"Fiyatın {lz.label} bölgesine gelmesini bekleyin",
                            timeframe=lz.timeframe,
                            timestamp=datetime.now(timezone.utc),
                            limit_entry_price=lz.entry_price,
                            metadata={
                                "pa_engine": True,
                                "concept": f"{lz.zone_type}_retest",
                                "confirmation": "limit_zone",
                                "confluence_count": 0,
                                "setup_index": len(setups) + 1,
                                "zone_top": lz.entry_price,
                                "zone_bottom": lz.stop_loss,
                                "scan_htf": htf,
                                "scan_mtf": mtf,
                                "scan_ltf": ltf,
                                "is_limit_zone": True,
                            },
                        )
                        setups.append({
                            "signal": lz_sig,
                            "confidence": lz.score,
                            "concept_name": lz.label,
                            "concept_score": lz.score,
                            "analysis": "",
                            "risk_assessment": f"R:R {lz.risk_reward:.1f}, limit zone",
                            "red_flags": [],
                            "trigger_conditions": [f"Fiyatın {lz.label} bölgesine gelmesini bekleyin"],
                        })

                if setups:
                    has_setup = True
                    signal = setups[0]["signal"]
                    score = setups[0]["confidence"]
                    ai_commentary = setups[0].get("analysis", "")

            except Exception as e:
                logger.error("PA Engine analyze failed for %s: %s", pair, e)

        # Fallback: run strategies if AI failed or disabled
        if not has_setup:
            try:
                signal = await self.scan_pair(
                    pair,
                    tf_hierarchy={"htf": htf, "mtf": mtf, "ltf": ltf},
                    df_dict=df_dict,
                    force_entry=True,
                )
                has_setup = signal is not None
                if has_setup:
                    score = signal.confidence_score
                    if signal.ai_analysis:
                        ai_commentary = signal.ai_analysis.get("analysis", "")
                    # Populate setups so detailed format is used
                    _concept = signal.strategy_name or ""
                    if _concept.startswith("AI ("):
                        _concept = _concept[4:-1] if _concept.endswith(")") else _concept[4:]
                    setups.append({
                        "signal": signal,
                        "confidence": score,
                        "concept_name": _concept,
                        "concept_score": 0,
                        "analysis": ai_commentary,
                        "risk_assessment": signal.ai_analysis.get("risk_assessment", "") if signal.ai_analysis else "",
                        "red_flags": signal.ai_analysis.get("red_flags", []) if signal.ai_analysis else [],
                        "trigger_conditions": [signal.trigger_reason] if signal.trigger_reason else [],
                    })
                else:
                    sweep_occurred = (mtf_df["sweep"] != 0).any() if "sweep" in mtf_df.columns else False
                    score_data = {
                        "base_score": 50,
                        "in_kill_zone": in_kz,
                        "kill_zone_name": kz_name_raw if kz_name_raw not in ("", "0", "nan", "None") else "",
                        "market_type": "forex" if not is_crypto else "crypto",
                        "htf_trend": htf_trend_int,
                        "mtf_trend": mtf_trend_int,
                        "ltf_trend": ltf_trend_int,
                        "signal_direction": htf_trend_int if htf_trend_int != 0 else 1,
                        "recent_sweep": sweep_occurred,
                    }
                    breakdown = get_score_breakdown(score_data)
                    score = breakdown.total
            except Exception as e:
                logger.error("Fallback strategy scan failed for %s: %s", pair, e)

        # Score emoji
        if score >= 85:
            score_emoji = "\u2705"
        elif score >= 75:
            score_emoji = "\u2705"
        elif score >= 50:
            score_emoji = "\u26a0\ufe0f"
        else:
            score_emoji = "\u274c"

        # 6. Build chart
        from notifications.chart_generator import extract_analysis_data, generate_chart
        chart_analysis = extract_analysis_data(pair, df_dict, analyze_config, signal)
        chart_analysis["score"] = score
        signal_2 = setups[1]["signal"] if len(setups) > 1 else None
        _chart_result = generate_chart(pair, ltf_df, chart_analysis, signal=signal, signal_2=signal_2)
        chart_path = _chart_result[0] if isinstance(_chart_result, tuple) else _chart_result

        # 10. Build message — Algola-style professional format
        pair_clean = pair.replace("/", "")
        tf_display = TF_DISPLAY_NAMES.get(ltf, ltf.upper())
        style_line = kz_text if kz_text else ""

        # Format supports/resistances with scores
        def _fmt_sr(levels):
            if not levels:
                return "  - N/A"
            lines_sr = []
            for lv in levels:
                score_txt = f" (Skor: {lv.get('score', 0)})" if lv.get("score", 0) > 0 else ""
                lines_sr.append(f"  • {_fmt_price(lv['price'])}{score_txt}")
            return "\n".join(lines_sr)

        sup_block = _fmt_sr(supports)
        res_block = _fmt_sr(resistances)

        # ── Helper ──
        def _rr(entry, sl, tp):
            risk = abs(entry - sl)
            return abs(tp - entry) / risk if risk > 0 else 0

        # ── Common blocks for both setup/no-setup ──
        # RSI
        rsi_val = None
        rsi_display = "N/A"
        if "rsi" in ltf_df.columns and not ltf_df["rsi"].isna().all():
            rsi_val = round(float(ltf_df["rsi"].iloc[-1]), 1)
            rsi_label = "Aşırı Alım" if rsi_val >= 70 else "Aşırı Satım" if rsi_val <= 30 else "Nötr"
            rsi_display = f"{rsi_val:.1f} ({rsi_label})"

        # Overall trend direction (majority vote)
        _trend_map = {1: "YUKARI", -1: "ASAGI", 0: "YATAY"}
        _trend_arrow = {1: "\u2197\ufe0f", -1: "\u2198\ufe0f", 0: "\u2194\ufe0f"}
        dominant_trend = htf_trend_int if htf_trend_int != 0 else mtf_trend_int
        trend_label = _trend_map.get(dominant_trend, "YATAY")
        trend_arrow = _trend_arrow.get(dominant_trend, "\u2194\ufe0f")

        # Trend strength as numeric (percentage of TF alignment)
        _trends = [htf_trend_int, mtf_trend_int, ltf_trend_int]
        _aligned = sum(1 for t in _trends if t == dominant_trend and t != 0)
        trend_strength_pct = round(_aligned / 3 * 100, 1) if dominant_trend != 0 else 0.0

        # Confidence breakdown compact line
        _breakdown_parts = []
        if hasattr(signal, "confidence_breakdown") and signal and signal.confidence_breakdown:
            _bd = signal.confidence_breakdown
        elif not has_setup:
            _bd = breakdown.to_dict() if "breakdown" in dir() and hasattr(breakdown, "to_dict") else {}
        else:
            _bd = {}
        _bonus_labels = {
            "base_score": "Baz",
            "kill_zone_bonus": "KZ",
            "htf_confluence_bonus": "HTF",
            "multi_tf_alignment_bonus": "TF Uyum",
            "multi_tf_conflict_penalty": "TF Celişki",
            "multi_model_bonus": "Multi",
            "fvg_ob_overlap_bonus": "FVG+OB",
            "recent_sweep_bonus": "Sweep",
            "high_volume_bonus": "Hacim",
            "funding_extreme_bonus": "Funding",
            "oi_divergence_bonus": "OI",
            "vpoc_confluence_bonus": "VPOC",
        }
        for _bk, _bl in _bonus_labels.items():
            _bv = _bd.get(_bk, 0)
            if _bv and abs(float(_bv)) >= 1:
                _bv_int = int(float(_bv))
                _breakdown_parts.append(f"{_bl}:{'+' if _bv_int > 0 else ''}{_bv_int}")
        breakdown_line = " | ".join(_breakdown_parts) if _breakdown_parts else ""

        # BTC trend for messaging — derive from HTF BTC data if available
        _btc_t_az = 0
        if pair != "BTC/USDT" and self.exchange:
            try:
                btc_df = await self.exchange.get_ohlcv("BTC/USDT", htf, limit=50)
                from core.signal_engine import run_core_analysis
                run_core_analysis(btc_df, timeframe=htf)
                _btc_t_az = int(btc_df["trend"].iloc[-1]) if "trend" in btc_df.columns else 0
            except Exception:
                _btc_t_az = 0
        _trend_map_tr = {1: "YUKARI TREND\u0130", -1: "D\u00dc\u015e\u00dc\u015e TREND\u0130", 0: "YATAY"}
        _btc_label = _trend_map_tr.get(_btc_t_az, "YATAY")
        _pair_label = _trend_map_tr.get(htf_trend_int, "YATAY")

        if has_setup and setups:
            # ── ALGOLA-STYLE DUAL SETUP FORMAT ──
            lines = [
                f"\U0001f4ca <b>{pair_clean} Analizi</b>",
                f"",
                f"\U0001f4c8 <b>Piyasa Yap\u0131s\u0131:</b>",
                f"\u2022 BTC: {_btc_label}",
                f"\u2022 Parite: {_pair_label}",
                f"",
                f"\u2501" * 16,
            ]

            for s_idx, s in enumerate(setups[:2], 1):
                _sig = s["signal"]
                _conf = s["confidence"]
                from notifications.signal_formatter import CONCEPT_DISPLAY
                _concept_raw = s.get("concept_name", f"setup_{s_idx}")
                _concept = CONCEPT_DISPLAY.get(_concept_raw, _concept_raw.replace("_", " ").title())
                _analysis = s.get("analysis", "")[:300]
                _dir_emoji = "\U0001f7e2" if _sig.direction == "long" else "\U0001f534"
                _dir_text = "LONG (Al\u0131\u015f)" if _sig.direction == "long" else "SHORT (Sat\u0131\u015f)"
                _entry_risk = abs(_sig.entry_price - _sig.stop_loss)

                # KOŞULLU / HAZIR
                _is_limit_zone = _sig.metadata.get("is_limit_zone", False)
                _is_cond = _is_limit_zone or bool(_sig.limit_entry_price and abs(_sig.limit_entry_price - _sig.entry_price) / _sig.entry_price > 0.001)
                _status_emoji = "\U0001f7e1" if _is_cond else "\U0001f7e2"
                _status_text = "KO\u015eULLU" if _is_cond else "HAZIR"

                # Tier + Grade
                _bd_sig = _sig.confidence_breakdown if hasattr(_sig, 'confidence_breakdown') and _sig.confidence_breakdown else {}
                if not isinstance(_bd_sig, dict):
                    try:
                        import json as _j
                        _bd_sig = _j.loads(_bd_sig) if isinstance(_bd_sig, str) else {}
                    except Exception:
                        _bd_sig = {}
                _tier = _bd_sig.get("tier", s.get("metadata", {}).get("score_breakdown", {}).get("tier", "?") if isinstance(s.get("metadata"), dict) else "?")
                _tier_emoji = {"S": "\U0001f451", "A": "\u2b50", "B": "\U0001f7e1", "C": "\U0001f7e0"}.get(_tier, "\u2753")
                _tier_label = {"S": "S-Tier", "A": "A-Tier", "B": "B-Tier", "C": "C-Tier"}.get(_tier, "?")
                _grade_text = f"{_tier_emoji} {_tier_label} ({_conf}/100)"

                # Position size from confidence
                if _conf >= 85:
                    _size_pct = 100
                elif _conf >= 75:
                    _size_pct = 75
                elif _conf >= 65:
                    _size_pct = 50
                else:
                    _size_pct = 25

                # Emoji progress bar
                _bar_filled = round(_conf / 100 * 10)
                _bar = "\u2593" * _bar_filled + "\u2591" * (10 - _bar_filled)

                # Entry zone — limit zone uses zone price, not current price
                _display_entry = _sig.limit_entry_price if _is_limit_zone else _sig.entry_price
                _display_risk = abs(_display_entry - _sig.stop_loss)
                if _is_limit_zone:
                    _entry_zone = f"{_fmt_price(_sig.limit_entry_price)}"
                elif _is_cond and _sig.limit_entry_price:
                    _entry_zone = f"{_fmt_price(_sig.limit_entry_price)} \u2014 {_fmt_price(_sig.entry_price)}"
                else:
                    _entry_zone = f"{_fmt_price(_sig.entry_price)} \u2014 {_fmt_price(_sig.entry_price)}"

                # TP lines (3-TP system: tp1, tp_mid, tp_final)
                _tp_lines = []
                _is_3tp_disp = len(_sig.take_profit) >= 3
                _tp_labels = (["TP1 (1/3)", "TP_mid 1.5R (1/3)", "TP_final (kalan 1/3)"]
                              if _is_3tp_disp else ["TP1 (1/3)", "TP2 (2/3)"])
                for i, tp in enumerate(_sig.take_profit):
                    _tp_r = abs(tp - _display_entry) / _display_risk if _display_risk > 0 else 0
                    _tp_pct = abs(tp - _display_entry) / _display_entry * 100 if _display_entry > 0 else 0
                    _label = _tp_labels[i] if i < len(_tp_labels) else f"TP{i+1}"
                    _tp_lines.append(f"\u2022 Hedef {i+1}: {_fmt_price(tp)} ({_tp_r:.1f}R %{_tp_pct:.2f}) \u2014 {_label}")

                # Trigger conditions (prefer structured list from AI)
                _trigger_lines = []
                _trigger_conds = s.get("trigger_conditions", [])
                if _trigger_conds and isinstance(_trigger_conds, list):
                    for cond in _trigger_conds[:3]:
                        if cond and str(cond).strip():
                            _trigger_lines.append(f"\u2022 {str(cond).strip()}")
                if not _trigger_lines:
                    _trigger_reason = _sig.trigger_reason or ""
                    if _trigger_reason:
                        for part in _trigger_reason.split(". "):
                            part = part.strip().rstrip(".")
                            if part:
                                _trigger_lines.append(f"\u2022 {part}")
                if _is_cond and _sig.limit_reason:
                    _trigger_lines.append(f"\u2022 {_sig.limit_reason}")
                if not _trigger_lines:
                    _trigger_lines.append(f"\u2022 Mevcut fiyattan market giri\u015f" if not _is_cond else f"\u2022 Yap\u0131sal seviyeye gerilemeyi bekleyin")

                lines.extend([
                    f"{_dir_emoji} <b>Setup #{s_idx}: {_concept}</b>",
                    f"{_status_emoji} {_status_text} | {_grade_text}",
                    f"{_bar}  Boyut: %{_size_pct}",
                    f"",
                    f"\U0001f4cd <b>\u0130\u015flem Plan\u0131:</b>",
                    f"\u2022 Y\u00f6n: <b>{_dir_text}</b>",
                    f"\u2022 Giri\u015f B\u00f6lgesi: {_entry_zone}",
                    f"\u2022 Zarar Durdur: {_fmt_price(_sig.stop_loss)}",
                ])
                lines.extend(_tp_lines)
                lines.append("")
                lines.append(f"\U0001f3af <b>Tetik Ko\u015fullar\u0131:</b>")
                lines.extend(_trigger_lines)
                lines.append("")
                lines.append(f"\u2501" * 16)

            if len(setups) < 2:
                lines.append(f"\u2139\ufe0f <i>\u0130kinci alternatif setup bulunamad\u0131.</i>")
                lines.append(f"\u2501" * 16)

            # AI Commentary (from first setup)
            _first_analysis = setups[0].get("analysis", "")
            if _first_analysis:
                _sentences = [s.strip() for s in _first_analysis.replace(". ", ".\n").split("\n") if s.strip()]
                _labels = ["Genel y\u00f6n", "Sebep", "Plan", "Dikkat"]
                lines.append(f"\U0001f916 <b>AI Yorumu:</b>")
                for _ai_idx, _sent in enumerate(_sentences[:4]):
                    _lbl = _labels[_ai_idx] if _ai_idx < len(_labels) else ""
                    lines.append(f"\u2022 {_lbl}: {_sent}" if _lbl else f"\u2022 {_sent}")
                lines.append("")
                lines.append(f"\u2501" * 16)

            # Example account calculation ($100 / 3x)
            _s1 = setups[0]["signal"]
            _s1_entry = _s1.limit_entry_price if _s1.metadata.get("is_limit_zone") else _s1.entry_price
            _s1_risk_pct = abs(_s1_entry - _s1.stop_loss) / _s1_entry * 100 if _s1_entry > 0 else 0
            _pos_size = 300.0
            _loss_amt = _pos_size * (_s1_risk_pct / 100)
            _tp1_pct = abs(_s1.take_profit[0] - _s1_entry) / _s1_entry * 100 if _s1.take_profit else 0
            # 3-TP: TP_final is always last element
            _tp2_pct = abs(_s1.take_profit[-1] - _s1_entry) / _s1_entry * 100 if len(_s1.take_profit) > 1 else 0

            lines.extend([
                f"\U0001f4b0 <b>\u00d6rnek Hesap ($100 / 3x kald\u0131ra\u00e7):</b>",
                f"\u2022 Pozisyon b\u00fcy\u00fckl\u00fc\u011f\u00fc: $300",
                f"\u2022 Zarar (SL): -${_pos_size * (_s1_risk_pct / 100):.2f}",
                f"\u2022 Kazan\u00e7 (TP1): +${_pos_size * (_tp1_pct / 100):.2f} (%50 kapat)",
                f"\u2022 Kazan\u00e7 (TP2): +${_pos_size * (_tp2_pct / 100):.2f} (kalan %50)",
                f"\u2022 Toplam PnL: +${_pos_size * ((_tp1_pct + _tp2_pct) / 2 / 100):.2f} (weighted)",
                f"",
                f"\u26a0\ufe0f <i>Bu bir yap\u0131sal analiz sonucudur. PA motorunun kesin sinyal "
                f"ko\u015fullar\u0131 kar\u015f\u0131lanm\u0131\u015ft\u0131r. \u0130\u015flem kararlar\u0131n\u0131z\u0131 kendi sorumlulu\u011funuzda verin.</i>",
            ])

            # Append limit zones if any
            if limit_zones:
                lines.append("")
                lines.append(f"\u2501" * 16)
                lines.append(f"\U0001f4cd <b>Limit Giri\u015f B\u00f6lgeleri:</b>")
                for lz in limit_zones[:4]:
                    _lz_dir = "\U0001f7e2 LONG" if lz.direction == "long" else "\U0001f534 SHORT"
                    _lz_tp_str = ""
                    if lz.take_profit:
                        _lz_tp_str = f"TP1: {_fmt_price(lz.take_profit[0])}"
                        if len(lz.take_profit) > 1:
                            # 3-TP: TP_final is last element
                            _lz_tp_str += f" | TP2: {_fmt_price(lz.take_profit[-1])}"
                    lines.append(
                        f"\u2022 {lz.label} | {_lz_dir} | "
                        f"Giri\u015f: {_fmt_price(lz.entry_price)} | "
                        f"SL: {_fmt_price(lz.stop_loss)} | "
                        f"{_lz_tp_str} | "
                        f"R:R: {lz.risk_reward:.1f} | "
                        f"Uzakl\u0131k: %{lz.distance_pct:.1f}"
                    )
        elif has_setup and signal:
            # ── FALLBACK: single setup from scan_pair ──
            dir_emoji = "\U0001f7e2" if signal.direction == "long" else "\U0001f534"
            dir_text = "LONG (Al\u0131\u015f)" if signal.direction == "long" else "SHORT (Sat\u0131\u015f)"
            entry_risk = abs(signal.entry_price - signal.stop_loss)

            # 3-TP system: tp1, tp_mid, tp_final
            tp_parts = []
            _is_3tp = len(signal.take_profit) >= 3
            _labels = (["TP1 (1/3)", "TP_mid 1.5R (1/3)", "TP_final (kalan 1/3)"]
                       if _is_3tp else ["TP1 (1/3)", "TP2 (2/3)"])
            for i, tp in enumerate(signal.take_profit):
                tp_r = abs(tp - signal.entry_price) / entry_risk if entry_risk > 0 else 0
                tp_pct = abs(tp - signal.entry_price) / signal.entry_price * 100
                _label = _labels[i] if i < len(_labels) else f"TP{i+1}"
                tp_parts.append(f"\u2022 Hedef {i+1}: {_fmt_price(tp)} ({tp_r:.1f}R %{tp_pct:.2f}) \u2014 {_label}")

            ai_block = ""
            if ai_commentary:
                ai_block = f"\n\U0001f916 <b>AI Yorumu:</b>\n<i>{ai_commentary[:300]}</i>"

            lines = [
                f"\U0001f4ca <b>{pair_clean} Analizi</b>",
                f"",
                f"\U0001f4c8 <b>Piyasa Yap\u0131s\u0131:</b>",
                f"\u2022 BTC: {_btc_label}",
                f"\u2022 Parite: {_pair_label}",
                f"",
                f"\u2501" * 16,
                f"{dir_emoji} <b>{dir_text}</b> | G\u00fcven: <b>{score}/100</b>",
                f"",
                f"\U0001f4cd <b>\u0130\u015flem Plan\u0131:</b>",
                f"\u2022 Giri\u015f: {_fmt_price(signal.entry_price)}",
                f"\u2022 Zarar Durdur: {_fmt_price(signal.stop_loss)}",
            ]
            lines.extend(tp_parts)
            lines.extend([
                f"{ai_block}" if ai_block else None,
                f"",
                f"\u26a0\ufe0f <i>Otomatik analiz. \u0130\u015flem karar\u0131 sizin sorumlulu\u011funuzdad\u0131r.</i>",
            ])
        else:
            # ── SETUP YOK ──
            trends = [htf_trend_int, mtf_trend_int, ltf_trend_int]
            long_count = sum(1 for t in trends if t == 1)
            short_count = sum(1 for t in trends if t == -1)
            if long_count >= 2:
                rec_dir = "LONG"
                rec_emoji = "\U0001f7e2"
            elif short_count >= 2:
                rec_dir = "SHORT"
                rec_emoji = "\U0001f534"
            else:
                rec_dir = "BEKLE"
                rec_emoji = "\u23f3"

            ai_block = ""
            if ai_commentary:
                ai_block = f"\n\U0001f916 <b>AI Yorumu:</b>\n<i>{ai_commentary[:300]}</i>"

            lines = [
                f"\U0001f4ca <b>{pair_clean} Analizi</b>",
                f"",
                f"\U0001f4c8 <b>Piyasa Yap\u0131s\u0131:</b>",
                f"\u2022 BTC: {_btc_label}",
                f"\u2022 Parite: {_pair_label}",
                f"",
                f"{rec_emoji} <b>Y\u00f6n: {rec_dir}</b>",
                f"\U0001f4c8 E\u011filim: {trend_label} {trend_arrow} | RSI: {rsi_display}",
                f"",
                f"\U0001f6e1 {sup_block}",
                f"\U0001f9f1 {res_block}",
                f"{ai_block}" if ai_block else None,
                f"",
                f"\u23f3 <b>AI \u00d6nerisi: BEKLE</b> \u2014 Uygun pozisyon bulunamad\u0131.",
                f"\u26a0\ufe0f <i>Fiyat \u00f6nemli bir seviyeye geldi\u011finde sinyal verilecek.</i>",
            ]

            # Show limit zones even when no immediate setup
            if limit_zones:
                lines.append("")
                lines.append(f"\u2501" * 16)
                lines.append(f"\U0001f4cd <b>Limit Giri\u015f B\u00f6lgeleri:</b>")
                for lz in limit_zones[:4]:
                    _lz_dir = "\U0001f7e2 LONG" if lz.direction == "long" else "\U0001f534 SHORT"
                    _lz_tp_str = ""
                    if lz.take_profit:
                        _lz_tp_str = f"TP1: {_fmt_price(lz.take_profit[0])}"
                        if len(lz.take_profit) > 1:
                            # 3-TP: TP_final is last element
                            _lz_tp_str += f" | TP2: {_fmt_price(lz.take_profit[-1])}"
                    lines.append(
                        f"\u2022 {lz.label} | {_lz_dir} | "
                        f"Giri\u015f: {_fmt_price(lz.entry_price)} | "
                        f"SL: {_fmt_price(lz.stop_loss)} | "
                        f"{_lz_tp_str} | "
                        f"R:R: {lz.risk_reward:.1f} | "
                        f"Uzakl\u0131k: %{lz.distance_pct:.1f}"
                    )

        lines = [l for l in lines if l is not None]
        analysis_text = "\n".join(lines)

        chart_caption = f"\U0001f4ca {pair_clean} 1h | {_trend_map_tr.get(dominant_trend, 'YATAY')}"

        return {
            "analysis_text": analysis_text,
            "setups": setups,
            "has_setup": has_setup,
            "chart_path": chart_path,
            "chart_caption": chart_caption,
            "df_dict": df_dict,
        }

    async def _scan_pairs_batch(
        self,
        pairs: list[tuple[str, str]],
        hierarchies: list[tuple[int, dict]],
        scan_tfs: list[str],
        now: float,
    ) -> int:
        """Scan a batch of pairs with given hierarchies. Returns signal count.

        Optimizations vs. original:
        - BTC 4H fetched once per batch, reused for all pairs
        - No-setup cooldown: skip pair+hierarchy if AI said 'no setup' recently
        - Concurrent scanning: up to MAX_CONCURRENT_AI_SCANS pairs in parallel
        """
        if not pairs:
            return 0

        mtype = pairs[0][1]
        logger.info("Scanning %d %s pairs (%d hierarchies)", len(pairs), mtype, len(hierarchies))

        # ── Pre-fetch BTC 15m, build 4H (consistent with backtest) ──
        cached_btc_df = None
        if mtype == "crypto":
            try:
                from core.signal_engine import run_core_analysis
                from backtest.system_backtester import resample_ohlcv
                btc_15m = await self.exchange.get_ohlcv("BTC/USDT", "15m")
                if btc_15m is not None and not btc_15m.empty:
                    if btc_15m.index.tz is None:
                        btc_15m = btc_15m.copy()
                        btc_15m.index = btc_15m.index.tz_localize("UTC")
                    btc_4h = resample_ohlcv(btc_15m, "4h")
                    run_core_analysis(btc_4h, swing_length=5, timeframe="4h")
                    cached_btc_df = btc_4h
                    logger.info("BTC 4H built from 15m for batch (%d candles)", len(btc_4h))
            except Exception as e:
                logger.debug("BTC 4H build failed: %s", e)

        # ── Clean expired no-setup cooldowns ──
        expired_keys = [k for k, ts in self._no_setup_cooldowns.items() if now - ts > NO_SETUP_COOLDOWN]
        for k in expired_keys:
            del self._no_setup_cooldowns[k]

        signals_found = 0
        sem = asyncio.Semaphore(MAX_CONCURRENT_AI_SCANS)

        async def _scan_one_pair(pair: str, market_type: str) -> int:
            """Scan a single pair through active hierarchies. Returns 0 or 1."""
            if not self._running:
                return 0

            pair_exchange = self._get_exchange_for(market_type)
            if pair_exchange is None:
                return 0

            # Fetch 15m as base, build 1h/4h from it (consistent with backtest)
            all_data = {}
            try:
                from backtest.system_backtester import resample_ohlcv
                raw_15m = await pair_exchange.get_ohlcv(pair, "15m")
                if raw_15m.index.tz is None:
                    raw_15m = raw_15m.copy()
                    raw_15m.index = raw_15m.index.tz_localize("UTC")
                all_data["15m"] = raw_15m
                all_data["1h"] = resample_ohlcv(raw_15m, "1h")
                all_data["4h"] = resample_ohlcv(raw_15m, "4h")
            except Exception as e:
                logger.warning("Failed to fetch/build TFs for %s: %s", pair, e, exc_info=True)
            if not all_data:
                logger.error("No TF data at all for %s", pair)
                return 0

            # Fetch higher TFs directly (for swing/position hierarchies)
            for tf in scan_tfs:
                if tf not in all_data and tf in ("1d", "1w"):
                    try:
                        all_data[tf] = await pair_exchange.get_ohlcv(pair, tf)
                    except Exception as e:
                        logger.warning("Failed to fetch %s %s: %s", pair, tf, e)

            # Try only the active (due) hierarchies, stop at first signal
            for idx, hierarchy in hierarchies:
                if not self._running:
                    break

                # Skip if AI recently said "no setup" for this pair+hierarchy
                cooldown_key = (pair, hierarchy["ltf"])
                if cooldown_key in self._no_setup_cooldowns:
                    remaining = int(NO_SETUP_COOLDOWN - (now - self._no_setup_cooldowns[cooldown_key]))
                    # TRACE: INFO seviyesine yükseltildi (geçici, silent reject debug)
                    logger.info("TRACE_NO_SETUP_COOLDOWN: %s %s skipped (%ds remaining)", pair, hierarchy["ltf"], remaining)
                    continue

                try:
                    async with sem:
                        signal = await self.scan_pair(
                            pair,
                            tf_hierarchy=hierarchy,
                            df_dict=all_data,
                            market_type=market_type,
                            cached_btc_df=cached_btc_df,
                        )
                except Exception as e:
                    logger.error(
                        "Scan failed for %s (%s/%s/%s): %s",
                        pair, hierarchy["htf"], hierarchy["mtf"], hierarchy["ltf"], e,
                        exc_info=True,
                    )
                    continue

                if signal is None:
                    # AI said "no setup" — record cooldown so we don't rescan immediately
                    self._no_setup_cooldowns[cooldown_key] = now
                    # TRACE: scan_pair None döndürdü, niye?
                    logger.info("TRACE_SCAN_NONE: %s %s/%s/%s scan_pair returned None — set no_setup_cooldown",
                                pair, hierarchy.get("htf"), hierarchy.get("mtf"), hierarchy.get("ltf"))
                    continue

                # TRACE: scan_pair signal döndü, hangi filter takılacak?
                logger.info(
                    "TRACE_SIGNAL_RETURNED: %s %s/%s/%s concept=%s dir=%s score=%d rr=%.2f — entering filter chain",
                    pair, hierarchy.get("htf"), hierarchy.get("mtf"), hierarchy.get("ltf"),
                    signal.metadata.get("concept", signal.strategy_name) if signal.metadata else signal.strategy_name,
                    signal.direction, signal.confidence_score, signal.risk_reward,
                )

                # ── 4h SL cooldown — aligned with backtest ──
                if self.signal_tracker:
                    sl_time = self.signal_tracker.sl_cooldowns.get(signal.pair, 0)
                    if sl_time and (now - sl_time) < SL_COOLDOWN_SECONDS:
                        remaining_h = (SL_COOLDOWN_SECONDS - (now - sl_time)) / 3600
                        logger.info(
                            "SL cooldown: %s skipped (%.1fh remaining of 4h)",
                            signal.pair, remaining_h,
                        )
                        break
                    elif sl_time and (now - sl_time) >= SL_COOLDOWN_SECONDS:
                        # Cooldown expired — clean up
                        del self.signal_tracker.sl_cooldowns[signal.pair]

                # ── Zone fingerprint dedup (6h window) — aligned with backtest ──
                zone_fp = None
                if signal.metadata:
                    zt = signal.metadata.get("zone_top")
                    zb = signal.metadata.get("zone_bottom")
                    if zt and zb:
                        concept = signal.metadata.get("concept", signal.strategy_name) if signal.metadata else signal.strategy_name
                        zone_fp = f"{concept}|{signal.direction}|{zt:.6g}|{zb:.6g}"
                        if zone_fp in self._used_zones:
                            zone_age_h = (now - self._used_zones[zone_fp]) / 3600
                            if zone_age_h < ZONE_DEDUP_HOURS:
                                logger.info(
                                    "Zone dedup: %s %s skipped (zone traded %.1fh ago, window=%dh)",
                                    signal.pair, signal.strategy_name, zone_age_h, ZONE_DEDUP_HOURS,
                                )
                                # Save to near misses for zone dedup analysis
                                concept = signal.metadata.get("concept", "") if signal.metadata else ""
                                saved = await self._save_filtered_signal(
                                    signal.pair, concept, signal.direction,
                                    signal.confidence_score, signal.risk_reward,
                                    signal.entry_price, signal.stop_loss,
                                    signal.take_profit,
                                    f"zone_dedup_{zone_age_h:.1f}h",
                                    signal.metadata.get("confirmation", "") if signal.metadata else "",
                                    signal.timeframe or "",
                                    {"zone_fp": zone_fp, "zone_age_h": round(zone_age_h, 2),
                                     "score_breakdown": signal.confidence_breakdown} if signal.confidence_breakdown else None,
                                )
                                if not saved:
                                    pass  # dedup or error — already logged
                                break
                            else:
                                # Window expired — allow re-entry
                                logger.info(
                                    "Zone dedup: %s %s allowed (zone traded %.1fh ago, window=%dh expired)",
                                    signal.pair, signal.strategy_name, zone_age_h, ZONE_DEDUP_HOURS,
                                )

                # Per-pair signal cooldown (skip in signal_only — align with backtest)
                is_signal_only = self.config.get("mode") == "signal_only"
                if not is_signal_only:
                    last_sent = self._signal_cooldowns.get(signal.pair, 0)
                    if now - last_sent < SIGNAL_PAIR_COOLDOWN:
                        remaining = int(SIGNAL_PAIR_COOLDOWN - (now - last_sent))
                        logger.info(
                            "Signal cooldown: %s skipped (%ds remaining)",
                            signal.pair, remaining,
                        )
                        break

                # Duplicate check — scan ALL recent signals for this pair (not just last one)
                # _last_signal_levels[pair] is a list of recent signals (not a single dict)
                recent_sigs = self._last_signal_levels.get(signal.pair, [])
                # Clean expired entries
                recent_sigs = [s for s in recent_sigs if (now - s["time"]) < DUPLICATE_MEMORY_HOURS * 3600]
                self._last_signal_levels[signal.pair] = recent_sigs

                _dup_blocked = False
                for prev_sig in recent_sigs:
                    same_direction = prev_sig.get("direction") == signal.direction
                    hours_ago = (now - prev_sig["time"]) / 3600

                    # Same pair + same direction = skip regardless of strategy
                    if same_direction:
                        old_risk = abs(prev_sig["entry"] - prev_sig["sl"])
                        sl_shift = abs(signal.stop_loss - prev_sig["sl"])
                        if old_risk == 0 or sl_shift < old_risk * 3:
                            logger.info(
                                "Duplicate signal skipped: %s %s %s (same pair+dir as %.1fh ago [%s], SL shift=%.4f < 3x risk=%.4f)",
                                signal.pair, signal.strategy_name, signal.direction,
                                hours_ago, prev_sig.get("strategy", "?"), sl_shift, old_risk * 3,
                            )
                            _dup_blocked = True
                            break

                    # Note: opposite direction is allowed — different setup/zone
                if _dup_blocked:
                    break

                # ── Correlation + open risk gate ──
                # Skip in signal_only mode — no real trades
                is_signal_only = self.config.get("mode") == "signal_only"
                if self.exchange and not is_signal_only:
                    try:
                        positions = await self.exchange.get_open_positions()
                        # 3.2: max_correlated_trades enforce
                        max_corr = self.risk_config.get("max_correlated_trades", 2)
                        corr_group = _MAJOR_CORR_GROUP.get(signal.pair.split("/")[0])
                        if corr_group:
                            corr_count = sum(
                                1 for p in positions
                                if _MAJOR_CORR_GROUP.get(p.symbol.split("/")[0]) == corr_group
                            )
                            if corr_count >= max_corr:
                                logger.info(
                                    "Correlated trade limit: %s group=%s count=%d >= %d — skipped",
                                    signal.pair, corr_group, corr_count, max_corr,
                                )
                                break
                        # 3.3: open risk >= daily limit → block
                        max_daily = self.risk_config.get("max_daily_loss_pct", 3.0)
                        risk_per_trade = self.risk_config.get("risk_per_trade_pct", 1.0)
                        open_risk_pct = len(positions) * risk_per_trade
                        if open_risk_pct >= max_daily:
                            logger.info(
                                "Open risk limit: %d positions × %.1f%% = %.1f%% >= daily limit %.1f%% — skipped",
                                len(positions), risk_per_trade, open_risk_pct, max_daily,
                            )
                            break
                    except Exception as e:
                        logger.debug("Correlation/risk check failed: %s", e)

                # Market-entry concepts: dispatch immediately (no zone monitoring)
                if signal.metadata and signal.metadata.get("market_entry"):
                    logger.info(
                        "MARKET ENTRY: %s %s %s conf=%d — dispatching immediately",
                        signal.pair, signal.direction, signal.strategy_name,
                        signal.confidence_score,
                    )
                    try:
                        await self._handle_signal(signal)
                        self._signal_cooldowns[signal.pair] = now
                        self._last_signal_levels.setdefault(signal.pair, []).append({
                            "strategy": signal.strategy_name,
                            "direction": signal.direction,
                            "entry": signal.entry_price,
                            "sl": signal.stop_loss,
                            "time": now,
                        })
                        # Mark zone as used (aligned with backtest zone dedup)
                        if zone_fp:
                            self._used_zones[zone_fp] = now
                    except Exception as e:
                        logger.error("Market-entry dispatch failed for %s: %s", signal.pair, e)
                    return 1

                # Limit-entry concepts: store as TradeSetup for zone monitoring
                setup = self._signal_to_setup(signal, hierarchy, market_type)

                async with self._setup_lock:
                    self._remove_superseded_setups(setup)
                    self._active_setups[setup.setup_id] = setup

                # Zone dedup: mark as used only when SIGNAL IS SENT (not just stored)
                # Setup stored = pending limit order, zone not "consumed" yet
                # Zone will be marked used when signal is actually dispatched to Telegram
                setup._zone_fp = zone_fp  # save for later marking

                _tier = setup.confidence_breakdown.get("tier", "?") if isinstance(setup.confidence_breakdown, dict) else "?"
                logger.info(
                    "SETUP STORED: %s %s zone=[%.4f - %.4f] conf=%d strategy=%s tf=%s/%s/%s tier=%s",
                    setup.pair, setup.direction,
                    setup.entry_zone_low, setup.entry_zone_high,
                    setup.confidence_score, setup.strategy_name,
                    hierarchy["htf"], hierarchy["mtf"], hierarchy["ltf"], _tier,
                )
                return 1  # signal found

            return 0  # no signal for any hierarchy

        # ── Run all pairs concurrently (bounded by semaphore) ──
        tasks = [_scan_one_pair(pair, mt) for pair, mt in pairs]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error("Pair scan task failed for %s: %s", pairs[i][0], result)
            elif isinstance(result, int):
                signals_found += result

        return signals_found

    async def _analysis_loop(self) -> None:
        """Analysis loop — runs full cascade analysis (4H→1H→15m) on a longer interval.

        Produces TradeSetup objects stored in _active_setups.
        The _monitor_loop checks prices against these setups every scan_interval.

        Crypto: 15m/1h/4h hierarchies (SCAN_HIERARCHIES)
        Forex:  5m/15m/1h hierarchy (FOREX_SCAN_HIERARCHIES), separate interval
        """
        analysis_interval = self.config.get("analysis_interval", 300)
        forex_scan_interval = self.config.get("forex_scan_interval", 900)

        # Track last scan time per hierarchy index
        _hierarchy_last_scan: dict[int, float] = {}
        _forex_hierarchy_last_scan: dict[int, float] = {}
        _last_forex_scan: float = 0.0

        while self._running:
            pairs = self._get_pairs()
            # stocks use same Bitget exchange + hierarchies as crypto
            crypto_pairs = [(p, t) for p, t in pairs if t in ("crypto", "stocks")]
            forex_pairs = [(p, t) for p, t in pairs if t == "forex"]

            if self._scan_count == 0:
                crypto_count = sum(1 for _, t in crypto_pairs if t == "crypto")
                stocks_count = sum(1 for _, t in crypto_pairs if t == "stocks")
                forex_count = len(forex_pairs)
                logger.info(
                    "Analysis loop started | %d pairs (%d crypto, %d stocks, %d forex) | "
                    "Crypto: %d hierarchies | Forex: %s | Analysis interval=%ds",
                    len(pairs), crypto_count, stocks_count, forex_count,
                    len(SCAN_HIERARCHIES),
                    "1h/15m/5m" if forex_count > 0 else "disabled",
                    analysis_interval,
                )

            self._scan_count += 1
            now = time.time()

            # ── Determine active crypto hierarchies ──
            crypto_active = []
            for idx, hierarchy in enumerate(SCAN_HIERARCHIES):
                cooldown = hierarchy.get("cooldown", 900)
                last = _hierarchy_last_scan.get(idx, 0)
                if now - last >= cooldown:
                    crypto_active.append((idx, hierarchy))

            # ── Determine active forex hierarchies ──
            forex_active = []
            forex_due = now - _last_forex_scan >= forex_scan_interval
            if forex_due and forex_pairs:
                for idx, hierarchy in enumerate(FOREX_SCAN_HIERARCHIES):
                    cooldown = hierarchy.get("cooldown", 300)
                    last = _forex_hierarchy_last_scan.get(idx, 0)
                    if now - last >= cooldown:
                        forex_active.append((idx, hierarchy))

            if not crypto_active and not forex_active:
                await asyncio.sleep(analysis_interval)
                continue

            # Log what's being scanned
            labels = []
            if crypto_active:
                labels.append(f"crypto+stocks({len(crypto_pairs)}p)")
            if forex_active:
                labels.append(f"forex({len(forex_pairs)}p)")
            logger.info("Scan cycle #%d — %s", self._scan_count, " + ".join(labels))

            signals_found = 0

            # Pre-fetch account state once per scan cycle
            self._cached_account_state = None
            try:
                if self.exchange:
                    balance = await self.exchange.get_balance()
                    positions = await self.exchange.get_open_positions()
                    daily_pnl = 0.0
                    if self.journal:
                        stats = await self.journal.get_daily_stats()
                        daily_pnl = stats.get("total_pnl", 0)
                        balance_total = balance.get("total", 1)
                        daily_pnl = (daily_pnl / balance_total * 100) if balance_total > 0 else 0
                    self._cached_account_state = {
                        "balance": balance.get("total", 0),
                        "open_trades": len(positions),
                        "daily_pnl_pct": daily_pnl,
                        "drawdown_pct": 0.0,
                    }
            except Exception as e:
                logger.debug("Account state pre-fetch failed: %s", e)

            # ── Scan crypto pairs ──
            if crypto_active and crypto_pairs:
                signals_found += await self._scan_pairs_batch(
                    crypto_pairs, crypto_active, ALL_SCAN_TFS, now,
                )
                for idx, _ in crypto_active:
                    _hierarchy_last_scan[idx] = now

            # ── Scan forex pairs ──
            if forex_active and forex_pairs:
                signals_found += await self._scan_pairs_batch(
                    forex_pairs, forex_active, FOREX_ALL_SCAN_TFS, now,
                )
                for idx, _ in forex_active:
                    _forex_hierarchy_last_scan[idx] = now
                _last_forex_scan = now

            logger.info(
                "Analysis cycle #%d complete — %d setups stored (%d active total)",
                self._scan_count, signals_found, len(self._active_setups),
            )

            # Track outcomes of filtered (near-miss) signals
            try:
                await self._update_filtered_outcomes()
            except Exception as e:
                logger.warning("filtered outcome update error: %s", e)

            await asyncio.sleep(analysis_interval)

    async def _monitor_loop(self) -> None:
        """Quick price monitoring loop — checks active setups every scan_interval.

        Fetches current price (get_ticker) for pairs with active setups.
        When price enters a setup's entry zone, triggers the notification pipeline.
        """
        interval = self.config.get("scan_interval", 60)

        while self._running:
            try:
                await self._check_setups_against_price()
            except Exception as e:
                logger.error("Monitor loop error: %s", e)

            await asyncio.sleep(interval)

    async def _check_setups_against_price(self) -> None:
        """Core monitoring: fetch prices, check zones, notify on hits."""
        now = time.time()

        # 1. Clean expired setups
        async with self._setup_lock:
            expired_ids = [
                sid for sid, setup in self._active_setups.items()
                if setup.is_expired(now)
            ]
            for sid in expired_ids:
                logger.debug("Setup expired: %s", sid)
                del self._active_setups[sid]

            # 2. Get pairs with un-notified setups
            pairs_to_check: dict[str, str] = {}  # pair -> market_type
            for setup in self._active_setups.values():
                if not setup.notified:
                    pairs_to_check[setup.pair] = setup.market_type

        if not pairs_to_check:
            return

        logger.debug("Monitoring %d pairs with active setups", len(pairs_to_check))

        # 3. Fetch current prices (cheap: single ticker per pair)
        prices: dict[str, float] = {}
        for pair, market_type in pairs_to_check.items():
            try:
                exchange = self._get_exchange_for(market_type)
                if exchange is None:
                    continue
                ticker = await exchange.get_ticker(pair)
                prices[pair] = ticker.last
            except Exception as e:
                logger.debug("Price fetch failed for %s: %s", pair, e)

        # 4. Check each setup against current price
        triggered_setups: list[TradeSetup] = []

        async with self._setup_lock:
            for setup in self._active_setups.values():
                if setup.notified:
                    continue

                price = prices.get(setup.pair)
                if price is None:
                    continue

                if not setup.price_in_zone(price):
                    continue

                # ── LimitWatcher Re-analysis ─────────────────────────────
                # When price reaches target zone, re-analyze to verify conditions
                # are still valid before sending as market signal.
                reanalysis_ok = True
                if setup.metadata.get("limit_watch", False):
                    try:
                        reanalysis_ok = await self._limitwatcher_reanalyze(setup, price)
                    except Exception as e:
                        logger.warning("LimitWatcher re-analysis EXCEPTION for %s: %s", setup.pair, e)
                        reanalysis_ok = True  # error = optimistic pass

                    if not reanalysis_ok:
                        logger.info(
                            "LimitWatcher: %s re-analysis FAILED — conditions no longer valid",
                            setup.pair,
                        )
                        setup.notified = True  # mark as done FIRST, before DB save
                        # Save to near-misses for outcome tracking
                        try:
                            _ra_meta = dict(setup.metadata) if setup.metadata else {}
                            _ra_meta["reanalysis_failed"] = True
                            _ra_meta["trigger_price"] = price
                            _entry = setup.limit_entry_price or (setup.entry_zone_low + setup.entry_zone_high) / 2
                            _tp = setup.limit_take_profit or setup.take_profit
                            _concept = _ra_meta.get("concept", setup.strategy_name or "")
                            # Clean concept name: "PA (fvg_retrace)" -> "fvg_retrace"
                            if "(" in _concept:
                                _concept = _concept.split("(")[1].rstrip(")")
                            await self._save_filtered_signal(
                                setup.pair,
                                _concept,
                                setup.direction,
                                setup.confidence_score,
                                setup.risk_reward or 0,
                                _entry,
                                setup.stop_loss,
                                _tp,
                                f"reanalysis_fail|{_concept}",
                                _ra_meta.get("confirmation", ""),
                                setup.scan_ltf or "15m",
                                _ra_meta,
                            )
                            logger.info("LimitWatcher: %s re-analysis fail saved to near-misses", setup.pair)
                        except Exception as e:
                            logger.warning("Failed to save re-analysis near-miss for %s: %s", setup.pair, e)
                        continue

                # Re-validate R:R at trigger price (entry drifted from analysis)
                from core.risk_manager import calculate_rr
                # 3-TP: TP_final is always last element (= setup quality measure)
                tp_for_rr = setup.take_profit[-1] if setup.take_profit else price
                live_rr = calculate_rr(price, setup.stop_loss, tp_for_rr)
                min_rr = (self.risk_config or {}).get("min_risk_reward", 2.0)
                if live_rr < min_rr:
                    logger.debug(
                        "Monitor: %s RR %.2f < min %.1f — deferring (not killing setup)",
                        setup.pair, live_rr, min_rr,
                    )
                    continue  # temporary — price may move to better zone edge

                # Price is in the entry zone — apply cooldown/duplicate checks
                is_signal_only = self.config.get("mode") == "signal_only"

                # 4h SL cooldown — aligned with backtest (keep in all modes)
                if self.signal_tracker:
                    sl_time = self.signal_tracker.sl_cooldowns.get(setup.pair, 0)
                    if sl_time and (now - sl_time) < SL_COOLDOWN_SECONDS:
                        remaining_h = (SL_COOLDOWN_SECONDS - (now - sl_time)) / 3600
                        logger.debug(
                            "Monitor: %s SL cooldown (%.1fh remaining) — deferring",
                            setup.pair, remaining_h,
                        )
                        continue

                # Pair cooldown + direction cooldown: skip in signal_only (backtest has none)
                if not is_signal_only:
                    last_sent = self._signal_cooldowns.get(setup.pair, 0)
                    if now - last_sent < SIGNAL_PAIR_COOLDOWN:
                        remaining = int(SIGNAL_PAIR_COOLDOWN - (now - last_sent))
                        logger.debug(
                            "Monitor: %s pair cooldown active (%ds left) — deferring",
                            setup.pair, remaining,
                        )
                        continue  # temporary — cooldown will expire

                # Duplicate check — scan all recent signals for same pair+dir
                recent_sigs = self._last_signal_levels.get(setup.pair, [])
                recent_sigs = [s for s in recent_sigs if (now - s["time"]) < DUPLICATE_MEMORY_HOURS * 3600]
                _monitor_dup = False
                for prev_sig in recent_sigs:
                    same_dir = prev_sig.get("direction") == setup.direction
                    if same_dir:
                        old_risk = abs(prev_sig["entry"] - prev_sig["sl"])
                        sl_shift = abs(setup.stop_loss - prev_sig["sl"])
                        if old_risk == 0 or sl_shift < old_risk * 3:
                            setup.notified = True  # permanent — same pair+dir already sent
                            logger.debug(
                                "Monitor: %s %s duplicate (same pair+dir as %s %.1fh ago)",
                                setup.pair, setup.direction, prev_sig.get("strategy", "?"),
                                (now - prev_sig["time"]) / 3600,
                            )
                            _monitor_dup = True
                            break
                if _monitor_dup:
                    continue

                setup.notified = True
                setup.notified_timestamp = now
                triggered_setups.append(setup)

        # 5. Send notifications (outside lock)
        for setup in triggered_setups:
            price = prices.get(setup.pair)
            if price is None:
                logger.error("Price missing for %s at notification time — skipping", setup.pair)
                continue
            logger.info(
                "ENTRY ZONE HIT: %s %s @ %.4f (zone=[%.4f - %.4f]) conf=%d",
                setup.pair, setup.direction, price,
                setup.entry_zone_low, setup.entry_zone_high,
                setup.confidence_score,
            )

            signal = self._setup_to_signal(setup, current_price=price)
            if signal is None:
                logger.info("Monitored setup %s validation failed on trigger (SL too tight or invalid)", setup.pair)
                continue

            # Entry = LIMIT order @ signal.entry_price (maker fee).
            # Only SL fires at market (stop-market via plan order); TPs are maker limits.
            # Tradeoff: if price wicks through zone and reverses without filling,
            # the order sits unfilled until SETUP_EXPIRY_CRYPTO (8h) or cancel.
            if signal.metadata is None:
                signal.metadata = {}
            signal.metadata["entry_type"] = "limit"

            try:
                await self._handle_signal(signal)
                # Mark zone as used NOW (signal actually sent, not just stored)
                _zfp = getattr(setup, '_zone_fp', None)
                if _zfp:
                    self._used_zones[_zfp] = time.time()
                    logger.info("Zone dedup: marked %s as used (signal sent)", _zfp)
            except Exception as e:
                logger.error("Signal delivery failed for %s — resurrecting setup: %s", setup.pair, e)
                async with self._setup_lock:
                    setup.notified = False
                    setup.notified_timestamp = 0.0
                continue

            async with self._setup_lock:
                self._signal_cooldowns[setup.pair] = now
                self._last_signal_levels.setdefault(setup.pair, []).append({
                    "strategy": setup.strategy_name,
                    "direction": setup.direction,
                    "entry": price,
                    "sl": setup.stop_loss,
                    "time": now,
                })

    async def _limitwatcher_reanalyze(self, setup: TradeSetup, current_price: float) -> bool:
        """LimitWatcher: re-analyze when price reaches setup zone.

        Runs a fresh PA Engine scan on the setup's pair/TFs to verify
        the original conditions are still valid.

        Returns True if conditions still hold, False if invalidated.
        """
        from core.pa_engine import PAEngine

        pair = setup.pair
        market_type = setup.market_type
        exchange = self._get_exchange_for(market_type)
        if exchange is None:
            return True  # can't verify, optimistic pass

        try:
            # Fetch fresh data for the setup's timeframes
            tfs = [setup.scan_ltf, setup.scan_mtf, setup.scan_htf]
            df_dict = {}
            for tf in tfs:
                if tf and tf not in df_dict:
                    df = await exchange.get_ohlcv(pair, tf, limit=300)
                    if df is not None and len(df) > 0:
                        df_dict[tf] = df

            if not df_dict:
                return True  # can't fetch, optimistic pass

            # Run core analysis on fresh data
            from core.signal_engine import run_core_analysis
            for tf, df in df_dict.items():
                run_core_analysis(df)

            # Run PA Engine
            pa_engine = PAEngine(
                config=self.config,
                risk_config=self.risk_config,
            )
            result = pa_engine.scan(df_dict, pair, market_type)

            # Check if any valid match exists in same direction
            if result.best_match and result.best_match.direction == setup.direction:
                logger.info(
                    "LimitWatcher: %s re-analysis PASSED (score=%d, rr=%.2f)",
                    pair, result.best_match.total_score, result.best_match.risk_reward,
                )
                return True

            return False

        except Exception as e:
            logger.warning("LimitWatcher re-analysis ERROR for %s: %s", pair, e)
            return True  # error = optimistic pass

    async def _save_filtered_signal(
        self,
        pair: str,
        concept: str,
        direction: str,
        score: float,
        risk_reward: float,
        entry_price: float,
        stop_loss: float,
        take_profit=None,
        reason: str = "",
        confirmation: str = "",
        timeframe: str = "",
        metadata=None,
    ) -> bool:
        """Save a filtered (near-miss) signal to DB with 4h dedup.

        Returns True if saved, False if duplicate or error.
        """
        # Parity log — every near-miss attempt (even duplicates emit the log)
        if _PARITY_LOG_ENABLED:
            _parity_sig(
                pair=pair,
                hier=timeframe or "?",
                concept=concept,
                direction=direction,
                score=score,
                rr=risk_reward,
                entry=entry_price,
                sl=stop_loss,
                tps=take_profit or [],
                outcome="near_miss",
                reason=reason,
            )

        if not self.db or not self.db.is_connected:
            return False
        try:
            existing = await self.db.fetch_one(
                """SELECT id FROM filtered_signals
                   WHERE pair=$1 AND concept=$2 AND direction=$3
                   AND created_at > NOW() - INTERVAL '4 hours'
                   LIMIT 1""",
                pair, concept, direction,
            )
            if existing:
                return False
            await self.db.execute(
                """INSERT INTO filtered_signals
                   (pair, concept, direction, score, risk_reward,
                    entry_price, stop_loss, take_profit,
                    reason, confirmation, timeframe, metadata)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)""",
                pair, concept, direction, score, risk_reward,
                entry_price, stop_loss,
                json.dumps(take_profit) if take_profit else None,
                reason, confirmation, timeframe,
                json.dumps(metadata) if metadata else None,
            )
            return True
        except Exception as e:
            logger.warning("filtered_signal insert failed: %s", e)
            return False

    async def _signal_outcome_loop(self) -> None:
        """Periodically check active signals for TP/SL outcomes."""
        _cycle = 0
        while self._running:
            if self.signal_tracker:
                try:
                    await self.signal_tracker.check_outcomes()
                except Exception as e:
                    logger.error("Signal outcome check error: %s", e)
                _cycle += 1
                if _cycle % 30 == 1:  # Log every ~5 minutes
                    logger.info("OUTCOME_LOOP: cycle #%d alive", _cycle)
            await asyncio.sleep(10)  # 10s polling

    async def _handle_signal(self, signal: Signal) -> None:
        """Handle a generated signal based on operating mode."""
        is_shadow = signal.metadata.get("shadow") if signal.metadata else None

        # Parity log — valid signal reaching _handle_signal (pre-WL check)
        if _PARITY_LOG_ENABLED:
            _md = signal.metadata or {}
            _concept = _md.get("concept") or signal.strategy_name or ""
            _hier = "%s/%s/%s" % (
                _md.get("htf", "?"), _md.get("mtf", "?"), _md.get("ltf", "?"),
            )
            _parity_sig(
                pair=signal.pair,
                hier=_hier,
                concept=_concept,
                direction=signal.direction,
                score=signal.confidence_score,
                rr=signal.risk_reward,
                entry=signal.entry_price,
                sl=signal.stop_loss,
                tps=signal.take_profit or [],
                outcome="valid",
                reason="",
            )

        # ── Whitelist check: non-WL pairs → near-miss ONLY (skip tracked_signals) ──
        wl = self.pair_fetcher.whitelist if self.pair_fetcher else set()
        if not is_shadow and wl and signal.pair not in wl:
            logger.info(
                "NON-WL pair → near-miss: %s %s (conf=%d)",
                signal.pair, signal.direction, signal.confidence_score,
            )
            concept = (signal.metadata or {}).get("concept", signal.strategy_name or "")
            tp_list = list(signal.take_profit) if signal.take_profit else []
            await self._save_filtered_signal(
                pair=signal.pair,
                concept=concept,
                direction=signal.direction,
                score=signal.confidence_score,
                risk_reward=signal.risk_reward,
                entry_price=signal.entry_price,
                stop_loss=signal.stop_loss,
                take_profit=tp_list,
                reason="non_wl_volume_observation",
                confirmation=(signal.metadata or {}).get("confirmation", ""),
                timeframe=(signal.metadata or {}).get("zone_tf", ""),
            )
            return  # No tracked_signals, no Telegram, no auto-trade

        # Record for dashboard tracking — returns False if dedup skipped
        if self.signal_tracker:
            try:
                recorded = await self.signal_tracker.record_signal(signal, shadow=is_shadow)
                if not recorded:
                    logger.info("_handle_signal: %s %s skipped (dedup) — no Telegram", signal.pair, signal.direction)
                    return
            except Exception as e:
                logger.error("Signal tracking failed: %s", e)

        if is_shadow:
            logger.info(
                "SHADOW signal recorded: %s %s (conf=%d, reason=%s)",
                signal.pair, signal.direction, signal.confidence_score, is_shadow,
            )
            return  # No Telegram, no auto-trade

        auto_config = self.config.get("auto_trade", {})
        auto_enabled = auto_config.get("enabled", False)

        # ── Auto-trade: R-based sizing, all valid signals ──
        if auto_enabled and self.order_manager:
            risk_r = auto_config.get("risk_r_usdt", 20.0)
            leverage = auto_config.get("leverage", 20)
            margin_mode = auto_config.get("margin_mode", "isolated")
            max_pos = auto_config.get("max_concurrent_positions", 10)

            # Acquire per-symbol lock to prevent concurrent trades on same pair
            if signal.pair not in self._autotrade_locks:
                self._autotrade_locks[signal.pair] = asyncio.Lock()
            lock = self._autotrade_locks[signal.pair]
            if lock.locked():
                logger.info("Auto-trade SKIP: another trade in progress for %s", signal.pair)
                return
            async with lock:
                try:
                    # Max concurrent position check — force fresh to avoid stale cache
                    # Count active positions + in-flight entries (other locked pairs)
                    # to prevent cap overshoot when multiple limit entries fill concurrently.
                    open_positions = await self.exchange.get_open_positions(force_fresh=True)
                    open_count = len(open_positions)
                    open_symbols = {p.symbol for p in open_positions}
                    in_flight = sum(
                        1 for sym, lk in self._autotrade_locks.items()
                        if lk.locked() and sym != signal.pair and sym not in open_symbols
                    )
                    total_active = open_count + in_flight
                    if total_active >= max_pos:
                        logger.info(
                            "Auto-trade SKIP: max positions reached (open=%d in-flight=%d total=%d/%d) for %s",
                            open_count, in_flight, total_active, max_pos, signal.pair,
                        )
                        if self.telegram:
                            await self.telegram.send_signal(signal)
                        return

                    # Duplicate pair check — normalize all symbol formats to base
                    def _base_symbol(s: str) -> str:
                        """Normalize any format to BASE/QUOTE (e.g. SOL/USDT)."""
                        if not s:
                            return ""
                        s = s.split(":")[0]  # Strip swap suffix
                        if "/" not in s and s.endswith("USDT"):
                            s = s[:-4] + "/USDT"  # SOLUSDT -> SOL/USDT
                        return s

                    # Dust filter: TP2 placement shaves 0.1% (position_manager.py:725) to
                    # avoid Bitget "position is insufficient" errors on precision drift.
                    # That leaves a tiny residual (~0.1% of original size) after TP2 fills.
                    # Without this filter, the residual counts as "open position" and
                    # locks the pair from new trades until manually cleaned up.
                    # Threshold $5: well below any real R=$20 notional ($50+ even at 10x lev)
                    # but clearly above any possible dust leftover.
                    MIN_POSITION_USDT = 5.0
                    pos_bases = set()
                    for p in open_positions:
                        if isinstance(p, dict):
                            sym = p.get("symbol", "")
                            amt = float(p.get("contracts") or p.get("amount") or 0)
                            price = float(p.get("entryPrice") or p.get("markPrice") or 0)
                        else:
                            sym = getattr(p, "symbol", "")
                            amt = float(getattr(p, "amount", 0) or 0)
                            price = float(getattr(p, "entry_price", 0) or 0)
                        notional = abs(amt) * price
                        if notional < MIN_POSITION_USDT:
                            logger.debug(
                                "Dust ignored for duplicate check: %s amount=%.6f notional=$%.2f < $%.0f",
                                sym, amt, notional, MIN_POSITION_USDT,
                            )
                            continue
                        pos_bases.add(_base_symbol(sym))
                    signal_base = _base_symbol(signal.pair)
                    if signal_base in pos_bases:
                        logger.info("Auto-trade SKIP: already have position on %s", signal.pair)
                        if self.telegram:
                            await self.telegram.send_signal(signal)
                        return
                except Exception as e:
                    logger.warning("Auto-trade position check failed: %s — falling back to Telegram", e)
                    if self.telegram:
                        await self.telegram.send_signal(signal)
                    return

                # R-based position sizing
                entry = signal.entry_price
                sl = signal.stop_loss
                risk_distance = abs(entry - sl)
                # Enforce minimum risk distance (0.1% of entry) to prevent
                # near-zero division blowing up position size
                min_risk_distance = entry * 0.001
                if risk_distance < min_risk_distance:
                    logger.warning(
                        "Auto-trade SKIP: risk_distance=%.8f < min=%.8f (0.1%% of entry) for %s",
                        risk_distance, min_risk_distance, signal.pair,
                    )
                    if self.telegram:
                        await self.telegram.send_message(
                            f"\u26a0\ufe0f Auto-trade SKIP: {signal.pair} risk distance too small"
                        )
                    return

                amount_coin = risk_r / risk_distance
                amount_usdt = amount_coin * entry

                # Safety caps: max notional $4000, max margin $400 (R=$20 tuned)
                max_notional = auto_config.get("max_notional_usdt", 4000.0)
                if amount_usdt > max_notional:
                    logger.warning(
                        "Auto-trade CAP: %s notional $%.0f > $%.0f cap — capping",
                        signal.pair, amount_usdt, max_notional,
                    )
                    amount_usdt = max_notional
                    amount_coin = amount_usdt / entry

                margin_needed = amount_usdt / leverage
                max_margin = auto_config.get("max_margin_usdt", 400.0)
                if margin_needed > max_margin:
                    logger.warning(
                        "Auto-trade CAP: %s margin $%.0f > $%.0f cap — capping",
                        signal.pair, margin_needed, max_margin,
                    )
                    amount_usdt = max_margin * leverage
                    amount_coin = amount_usdt / entry

                logger.info(
                    "Auto-trade EXECUTING: %s %s | R=$%.0f | entry=%.4f sl=%.4f | "
                    "risk_dist=%.4f | amount=%.4f coin ($%.0f notional, $%.0f margin) | %dx %s",
                    signal.pair, signal.direction, risk_r, entry, sl,
                    risk_distance, amount_coin, amount_usdt, amount_usdt / leverage, leverage, margin_mode,
                )

                # Pre-flight: validate market, min size, leverage tier, balance
                if hasattr(self.exchange, "preflight_check"):
                    ok, reason = await self.exchange.preflight_check(
                        symbol=signal.pair,
                        amount=amount_coin,
                        leverage=leverage,
                        notional=amount_usdt,
                    )
                    if not ok:
                        logger.warning("Auto-trade PREFLIGHT FAIL: %s — %s", signal.pair, reason)
                        if self.telegram:
                            await self.telegram.send_signal(signal)
                            await self.telegram.send_message(
                                f"\u26a0\ufe0f <b>Preflight FAIL</b>\n{signal.pair} — {reason}"
                            )
                        return

                # Send signal notification + chart BEFORE auto-trade attempt
                # This guarantees the chart is saved to DB even if the trade fails
                if self.telegram:
                    try:
                        await self.telegram.send_signal(signal)
                    except Exception as e:
                        logger.error("send_signal failed for %s: %s", signal.pair, e)

                try:
                    # Set margin mode (isolated) before leverage — must succeed
                    if hasattr(self.exchange, "set_margin_mode"):
                        mm_ok = await self.exchange.set_margin_mode(signal.pair, margin_mode)
                        if not mm_ok:
                            logger.error("Margin mode failed for %s — aborting auto-trade", signal.pair)
                            if self.telegram:
                                await self.telegram.send_message(
                                    f"\u274c <b>Margin mode HATA</b>\n{signal.pair} — {margin_mode} ayarlanamadı"
                                )
                            return

                    result = await self.order_manager.execute_signal(
                        signal=signal,
                        leverage=leverage,
                        amount_usdt=amount_usdt,
                    )

                    if result and result.status != "failed" and self.position_manager:
                        # entry_order_id only set if entry didn't fill immediately
                        # (limit pending). For market/already-filled, sl_order_id
                        # will be set, so the pending-cancel logic ignores it.
                        _entry_oid = ""
                        if not result.raw.get("_sl_order_id"):
                            _entry_oid = result.order_id or ""
                        self.position_manager.register_trade(
                            signal.pair,
                            tp1=result.raw.get("_tp1"),
                            tp2=result.raw.get("_tp2"),
                            tp_mid=result.raw.get("_tp_mid"),       # 3-TP: 1.5R intermediate
                            tp_final=result.raw.get("_tp_final"),   # 3-TP: signal TP2 (cap 2.5R)
                            original_amount=result.raw.get("_original_amount", 0.0),
                            initial_sl=result.raw.get("_initial_sl", 0.0),
                            sl_order_id=result.raw.get("_sl_order_id", ""),
                            tp1_order_id=result.raw.get("_tp1_order_id", ""),
                            entry_order_id=_entry_oid,
                            entry_price=signal.entry_price,
                            direction=signal.direction,
                        )
                    elif result and result.status == "failed":
                        # Auto-trade failed (emergency close ran or order rejected)
                        # Mark tracked_signal as cancelled so dashboard reflects reality
                        err_reason = str(result.raw.get("error", "unknown")) if result.raw else "unknown"
                        if self.signal_tracker:
                            try:
                                await self.signal_tracker.mark_auto_trade_failed(
                                    signal.pair, signal.direction, err_reason,
                                )
                            except Exception as _mark_e:
                                logger.error("mark_auto_trade_failed error: %s", _mark_e)

                    # Auto-trade FYI (signal notification already sent above)
                    if self.telegram:
                        await self._send_auto_trade_fyi(signal, result, risk_r, leverage)

                except Exception as e:
                    logger.error("Auto-trade FAILED for %s: %s", signal.pair, e, exc_info=True)
                    # Mark tracked_signal as cancelled
                    if self.signal_tracker:
                        try:
                            await self.signal_tracker.mark_auto_trade_failed(
                                signal.pair, signal.direction, f"exception: {e}",
                            )
                        except Exception as _mark_e:
                            logger.error("mark_auto_trade_failed error: %s", _mark_e)
                    if self.telegram:
                        await self.telegram.send_message(
                            f"\u274c <b>Auto-trade HATA</b>\n{signal.pair} {signal.direction}\n{e}"
                        )

                return

        # Normal mode: send signal for approval via Telegram
        if self.telegram:
            await self.telegram.send_signal(signal)
        else:
            logger.info(
                "Signal (no Telegram): %s %s @ %.4f | conf=%d",
                signal.pair, signal.direction, signal.entry_price, signal.confidence_score,
            )

    async def _send_auto_trade_fyi(self, signal, result, risk_r: float, leverage: int) -> None:
        """Send FYI notification to Telegram after auto-trade execution."""
        pair = signal.pair.replace("/", "")
        dir_emoji = "\U0001f7e2" if signal.direction == "long" else "\U0001f534"
        dir_text = "LONG" if signal.direction == "long" else "SHORT"
        bd = signal.confidence_breakdown if hasattr(signal, "confidence_breakdown") else {}
        if not isinstance(bd, dict):
            bd = {}
        tier = bd.get("tier", "?")
        tier_emoji = {"S": "\U0001f451", "A": "\u2b50", "B": "\U0001f7e1", "C": "\U0001f7e0"}.get(tier, "\u2753")
        concept = (signal.metadata or {}).get("concept", "?")

        if result and result.status != "failed":
            status = "\u2705 Açıldı"
            order_id = result.order_id or "\u2014"
        else:
            status = "\u274c HATA"
            order_id = "\u2014"

        _fmt = lambda p: f"${p:.6f}" if p < 0.01 else f"${p:.4f}" if p < 1 else f"${p:.2f}"
        tp1 = signal.take_profit[0] if signal.take_profit else 0
        # 3-TP: TP_final is always last element (was tp_list[1] in 2-TP)
        tp2 = signal.take_profit[-1] if signal.take_profit and len(signal.take_profit) >= 1 else tp1

        msg = (
            f"\U0001f916 <b>Auto-Trade {status}</b>\n\n"
            f"{dir_emoji} <b>{pair} {dir_text}</b>\n"
            f"{tier_emoji} {tier}-Tier | Skor: {signal.confidence_score} | {concept}\n\n"
            f"Giriş: {_fmt(signal.entry_price)}\n"
            f"SL: {_fmt(signal.stop_loss)}\n"
            f"TP1: {_fmt(tp1)}\n"
            f"TP2: {_fmt(tp2)}\n\n"
            f"Risk: ${risk_r:.0f} | Leverage: {leverage}x (isolated)\n"
            f"Order: <code>{order_id}</code>"
        )
        try:
            await self.telegram.send_message(msg)
        except Exception as e:
            logger.warning("Auto-trade FYI notification failed: %s", e)

    async def _position_monitor_loop(self) -> None:
        """Monitor open positions for trailing stop, exit conditions."""
        while self._running:
            if self.position_manager:
                try:
                    await self.position_manager.check_positions()
                except Exception as e:
                    logger.error("Position monitor error: %s", e)

            # Also check strategy exit conditions
            if self.exchange and self.strategy and self.journal:
                for trade in await self.journal.get_open_trades():
                    try:
                        await self._check_strategy_exit(trade)
                    except Exception as e:
                        logger.debug("Strategy exit check error: %s", e)

            await asyncio.sleep(10)

    async def _check_strategy_exit(self, trade: dict) -> None:
        """Check strategy exit conditions for an open trade.

        Loads the correct strategy that opened the trade (from metadata),
        runs a fresh analyze(), and passes the result to get_exit().
        Falls back to self.strategy if the original strategy can't be loaded.
        """
        pair = trade.get("pair", "")
        if not pair:
            return

        # Determine which TF hierarchy was used when the signal was generated
        trade_meta = trade.get("metadata", {})
        scan_htf = trade_meta.get("scan_htf")
        scan_mtf = trade_meta.get("scan_mtf")
        scan_ltf = trade_meta.get("scan_ltf")

        tf_config = self.config.get("timeframes", {})
        htf = scan_htf or tf_config.get("htf", "4h")
        mtf = scan_mtf or tf_config.get("mtf", "1h")
        ltf = scan_ltf or tf_config.get("ltf", "15m")

        try:
            # Use forex exchange for forex pairs
            is_forex = trade_meta.get("market_type") == "forex"
            exchange = self.forex_exchange if is_forex and self.forex_exchange else self.exchange
            if exchange is None:
                return

            df_dict = {}
            for tf in [htf, mtf, ltf]:
                df = await exchange.get_ohlcv(pair, tf, limit=100)
                df_dict[tf] = df
        except Exception:
            return

        from core.signal_engine import run_core_analysis
        for tf_name, df in df_dict.items():
            try:
                run_core_analysis(df, timeframe=tf_name)
            except Exception:
                return

        # Load the strategy that originally opened this trade
        strategy_name = trade_meta.get("strategy") or trade.get("strategy_name", "")
        exit_strategy = self.strategy  # fallback
        if strategy_name:
            try:
                exit_strategy = load_strategy(strategy_name)
            except (ImportError, Exception) as e:
                logger.debug(
                    "Could not load strategy '%s' for exit check on %s, using fallback: %s",
                    strategy_name, pair, e,
                )

        position = {
            "direction": trade.get("direction", "long"),
            "entry_price": trade.get("fill_price", trade.get("entry_price", 0)),
        }

        # Run fresh analyze() so get_exit() receives proper analysis data
        config_for_exit = dict(self.config)
        config_for_exit["current_pair"] = pair
        config_for_exit["timeframes"] = {"htf": htf, "mtf": mtf, "ltf": ltf}

        analysis = None
        try:
            analysis = exit_strategy.analyze(df_dict, config_for_exit)
        except Exception as e:
            logger.debug("Exit analyze() failed for %s (%s): %s", pair, strategy_name, e)

        exit_result = exit_strategy.get_exit(df_dict, position, analysis or {})

        if exit_result and exit_result.get("action") == "close":
            reason = exit_result.get("reason", "Strategy exit")
            logger.info("Strategy exit signal for %s (%s): %s", pair, exit_strategy.name, reason)

            if self.position_manager:
                await self.position_manager.close_position(pair, 100.0, reason)

    async def _connection_monitor_loop(self) -> None:
        """Monitor exchange and Telegram connections."""
        while self._running:
            # Check exchange health
            if self.exchange:
                try:
                    healthy = await self.exchange.health_check()
                    if not healthy:
                        logger.warning("Exchange connection unhealthy, reconnecting...")
                        await self.exchange.connect()
                except Exception as e:
                    logger.error("Exchange health check failed: %s", e)

            await asyncio.sleep(60)

    async def _approval_cleanup_loop(self) -> None:
        """Clean up expired pending signals."""
        while self._running:
            if self.approval_handler:
                expired = self.approval_handler.cleanup_expired()
                if expired:
                    logger.info("Expired %d pending signals: %s", len(expired), ", ".join(expired))

            await asyncio.sleep(15)  # Check every 15s instead of 60s

    async def _init_pair_fetcher(self) -> None:
        """Initialize pair fetcher and do initial fetch if auto_fetch enabled."""
        pair_filter = self.config.get("pair_filter", {})

        if not pair_filter.get("auto_fetch", False):
            logger.info("Pair auto-fetch disabled")
            return

        if not self.exchange:
            logger.warning("Cannot auto-fetch pairs: no exchange connected")
            return

        self.pair_fetcher = PairFetcher(
            exchange=self.exchange,
            config=self.config,
            pairs_path=self.pairs_path,
        )

        # Initial fetch
        try:
            pairs = await self.pair_fetcher.fetch_and_update()
            if pairs:
                # Reload pairs config
                self.pairs_config = load_json_config(self.pairs_path)
                logger.info("Auto-fetched %d pairs from exchange", len(pairs))

                # Log only — no Telegram spam for pair updates
        except Exception as e:
            logger.error("Initial pair fetch failed: %s", e)

    async def _pair_fetch_loop(self) -> None:
        """Periodic pair refresh loop (every 6 hours)."""
        if not self.pair_fetcher:
            return

        while self._running:
            await asyncio.sleep(6 * 3600)  # 6 hours

            if not self._running:
                break

            try:
                pairs = await self.pair_fetcher.fetch_and_update()
                if pairs:
                    self.pairs_config = load_json_config(self.pairs_path)
                    logger.info("Pair refresh: %d pairs updated", len(pairs))

                    # Log only — no Telegram spam for pair refresh
            except Exception as e:
                logger.error("Pair refresh failed: %s", e)

    async def _daily_summary_loop(self) -> None:
        """Send a daily market overview at 09:00 UTC+3 (Istanbul)."""
        from datetime import datetime, timedelta, timezone

        tz_istanbul = timezone(timedelta(hours=3))

        while self._running:
            now = datetime.now(tz_istanbul)
            # Calculate next 14:00
            target = now.replace(hour=14, minute=0, second=0, microsecond=0)
            if now >= target:
                target += timedelta(days=1)

            wait_seconds = (target - now).total_seconds()
            logger.info("Daily summary scheduled at 14:00 Istanbul (in %.0f min)", wait_seconds / 60)

            # Sleep until target time (check every 60s so we can stop)
            while wait_seconds > 0 and self._running:
                sleep_chunk = min(wait_seconds, 60)
                await asyncio.sleep(sleep_chunk)
                wait_seconds -= sleep_chunk

            if not self._running:
                break

            # Generate and send market overview
            try:
                await self._generate_daily_market_summary()
            except Exception as e:
                logger.error("Daily market summary failed: %s", e)

    async def _generate_daily_market_summary(self) -> None:
        """Fetch ticker data for all pairs and generate AI market overview."""
        if not self.exchange or not self.telegram:
            return

        pairs = self._get_pairs()
        if not pairs:
            return

        # Fetch tickers for top pairs (BTC first, then rest)
        tickers = []
        for pair, mtype in pairs[:30]:  # Limit to 30 to avoid rate limits
            try:
                ex = self._get_exchange_for(mtype)
                if ex is None:
                    continue
                ticker = await ex.get_ticker(pair)
                # Calculate 24h change %
                if ticker.high > 0 and ticker.low > 0 and ticker.last > 0:
                    # Approximate: use (last - low) / ((high+low)/2) as rough change
                    # Better: ccxt ticker often has 'percentage' but our Ticker doesn't store it
                    # Use a simple heuristic: fetch from exchange raw if possible
                    mid = (ticker.high + ticker.low) / 2
                    change_pct = ((ticker.last - mid) / mid * 100) if mid > 0 else 0
                else:
                    change_pct = 0

                tickers.append({
                    "symbol": pair,
                    "last": ticker.last,
                    "high": ticker.high,
                    "low": ticker.low,
                    "volume_usdt": ticker.volume * ticker.last,  # baseVolume * price
                    "change_pct": change_pct,
                })
                await asyncio.sleep(0.1)  # Rate limit spacing
            except Exception as e:
                logger.debug("Ticker fetch failed for %s: %s", pair, e)

        if len(tickers) < 3:
            logger.warning("Too few tickers for daily summary (%d)", len(tickers))
            return

        # Generate AI overview
        ai_cfg = self.config.get("ai", {})
        if not ai_cfg.get("enabled", False):
            return
        if not ai_cfg.get("commentary_enabled", True):
            return

        try:
            from ai.llm_provider import get_provider
            from ai.market_commentator import generate_market_overview
            from ai.news_fetcher import fetch_all_news

            # Fetch news in parallel
            news = await fetch_all_news(self.config)
            logger.info("Daily summary: %d news items fetched", len(news))

            llm = get_provider(ai_cfg)
            overview_text = await generate_market_overview(llm, tickers, news=news)

            if not overview_text:
                return

            # Find BTC for header
            btc = next((t for t in tickers if "BTC" in t["symbol"]), None)
            btc_line = ""
            if btc:
                btc_chg = btc["change_pct"]
                btc_emoji = "\U0001f7e2" if btc_chg >= 0 else "\U0001f534"
                btc_line = f"{btc_emoji} BTC: ${btc['last']:,.1f} ({btc_chg:+.1f}%)\n\n"

            # Count rising/falling
            rising = sum(1 for t in tickers if t["change_pct"] > 0)
            falling = len(tickers) - rising

            message = (
                f"\U0001f4ca <b>Günlük Piyasa Özeti</b>\n"
                f"{'=' * 28}\n\n"
                f"{btc_line}"
                f"\U0001f4c8 Yukselen: {rising} | \U0001f4c9 Dusen: {falling}\n\n"
                f"<i>{overview_text}</i>\n\n"
                f"\u23f0 <i>Sonraki ozet: yarin 14:00</i>"
            )

            await self.telegram.send_message(message)
            logger.info("Daily market summary sent (%d pairs, %d news)", len(tickers), len(news))

        except Exception as e:
            logger.error("Daily market overview generation failed: %s", e)

    async def warm_up(self) -> None:
        """Warm-up: load state, check positions, first scan notification."""
        logger.info("Warming up...")

        # Load existing positions
        if self.exchange:
            try:
                positions = await self.exchange.get_open_positions()
                logger.info("Found %d existing positions", len(positions))
            except Exception as e:
                logger.error("Warm-up position fetch failed: %s", e)

        # Rehydrate trail_state from Postgres — Railway wipes ephemeral FS on deploy.
        # Must run BEFORE check_positions() touches trail state.
        if self.position_manager:
            try:
                await self.position_manager.initialize_from_db()
            except Exception as e:
                logger.error("Trail state DB rehydrate failed: %s", e)

        # Auto-fetch pairs
        await self._init_pair_fetcher()

        # Startup info — log only, no Telegram spam
        pairs = self._get_pairs()
        crypto_count = sum(1 for _, m in pairs if m == "crypto")
        forex_count = sum(1 for _, m in pairs if m == "forex")
        logger.info(
            "Bot started: %d pairs (%d crypto, %d forex) | mode=%s",
            len(pairs), crypto_count, forex_count,
            self.config.get("mode", "signal_only"),
        )

    async def _update_filtered_outcomes(self) -> None:
        """Track outcomes of filtered (near-miss) setups.

        For each pending filtered signal (last 48h), check if price:
        - Reached entry → mark 'entry_reached'
        - After entry: hit TP1 → 'tp1_hit', hit SL → 'sl_hit'
        - After 48h still pending → 'expired'
        """
        if not self.db or not self.db.is_connected:
            return

        rows = await self.db.fetch(
            """SELECT id, pair, direction, entry_price, stop_loss,
                      take_profit, outcome, highest_rr, created_at
               FROM filtered_signals
               WHERE outcome IN ('pending', 'entry_reached', 'tp1_hit', 'tp_mid_hit')
                 AND created_at > NOW() - INTERVAL '30 days'
               ORDER BY created_at DESC
               LIMIT 200""",
        )

        if not rows:
            return

        # Collect unique pairs to fetch prices
        pairs_needed = list({r["pair"] for r in rows})
        prices: dict[str, float] = {}
        for pair in pairs_needed:
            try:
                ticker = await self.exchange.get_ticker(pair)
                if ticker and ticker.last:
                    prices[pair] = ticker.last
            except Exception:
                pass

        # For entry_reached/tp1_hit pairs, fetch recent candle high/low
        # to catch TP/SL hits that occur between scan cycles
        entry_reached_pairs = {r["pair"] for r in rows if r["outcome"] in ("entry_reached", "tp1_hit")}
        candle_hl: dict[str, dict] = {}
        for pair in entry_reached_pairs:
            try:
                ohlcv_df = await self.exchange.get_ohlcv(pair, "15m", limit=2)
                if ohlcv_df is not None and len(ohlcv_df) >= 1:
                    candle_hl[pair] = {
                        "high": float(ohlcv_df["high"].max()),
                        "low": float(ohlcv_df["low"].min()),
                    }
            except Exception:
                pass

        for row in rows:
          try:
            price = prices.get(row["pair"])
            if price is None:
                continue

            fs_id = row["id"]
            direction = row["direction"]
            entry = row["entry_price"]
            sl = row["stop_loss"]
            tps = row["take_profit"]  # JSONB → list or None
            if isinstance(tps, str):
                tps = json.loads(tps)
            tp1 = tps[0] if tps and len(tps) > 0 else None
            outcome = row["outcome"]
            highest_rr = row["highest_rr"] or 0

            risk = abs(entry - sl)
            if risk == 0:
                continue

            if outcome == "pending":
                # Check if price reached entry zone (within 0.1%)
                entry_reached = False
                if direction == "long" and price <= entry * 1.001:
                    entry_reached = True
                elif direction == "short" and price >= entry * 0.999:
                    entry_reached = True

                if entry_reached:
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET outcome = 'entry_reached'
                           WHERE id = $1""",
                        fs_id,
                    )

            elif outcome == "entry_reached":
                # Use candle high/low for TP/SL detection (catches wicks between scans)
                cd = candle_hl.get(row["pair"], {})
                check_high = cd.get("high", price)
                check_low = cd.get("low", price)

                # Calculate capped TP levels from stored TPs
                stored_tp1_r = abs(tp1 - entry) / risk if tp1 else 0.8
                tp1_r = min(stored_tp1_r, 0.8)  # cap at 0.8R
                tp1_level = entry + tp1_r * risk if direction == "long" else entry - tp1_r * risk

                # Track current RR using candle extremes
                if direction == "long":
                    current_rr = (check_high - entry) / risk
                else:
                    current_rr = (entry - check_low) / risk
                new_highest = max(highest_rr, current_rr)

                # Check TP1 hit
                tp1_hit = False
                if direction == "long" and check_high >= tp1_level:
                    tp1_hit = True
                elif direction == "short" and check_low <= tp1_level:
                    tp1_hit = True

                # Check SL hit
                sl_hit = False
                if direction == "long" and check_low <= sl:
                    sl_hit = True
                elif direction == "short" and check_high >= sl:
                    sl_hit = True

                # If both hit same candle, SL takes priority (conservative)
                if tp1_hit and sl_hit:
                    tp1_hit = False

                if tp1_hit:
                    # TP1 hit → 1/3 partial, SL moves to BE
                    # PnL in R terms: tp1_r / 3
                    _pnl = round(tp1_r / 3, 2)
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET outcome = 'tp1_hit', outcome_at = NOW(),
                               outcome_price = $2, highest_rr = $3, pnl_pct = $4
                           WHERE id = $1""",
                        fs_id, tp1_level, new_highest, _pnl,
                    )
                elif sl_hit:
                    # Full SL = -1R
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET outcome = 'sl_hit', outcome_at = NOW(),
                               outcome_price = $2, highest_rr = $3, pnl_pct = -1.0
                           WHERE id = $1""",
                        fs_id, sl, new_highest,
                    )
                elif new_highest != highest_rr:
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET highest_rr = $2
                           WHERE id = $1""",
                        fs_id, new_highest,
                    )

            elif outcome == "tp1_hit":
                # After TP1: SL is at BE (entry). Wait for next TP or BE exit.
                # 3-TP system: TP1 → TP_mid (1.5R) → TP_final (2.5R cap)
                # 2-TP legacy:  TP1 → TP2 (2.5R cap)
                cd = candle_hl.get(row["pair"], {})
                check_high = cd.get("high", price)
                check_low = cd.get("low", price)

                # Calculate capped TP levels from stored TPs
                stored_tp1_r = abs(tp1 - entry) / risk if tp1 else 0.8
                tp1_r = min(stored_tp1_r, 0.8)
                tps_list = tps  # already parsed above
                is_3tp_nm = tps_list and len(tps_list) >= 3
                # 3-TP: tps[1] = TP_mid, tps[2] = TP_final
                # 2-TP: tps[1] = TP_final (legacy)
                if is_3tp_nm:
                    next_tp_val = tps_list[1]  # TP_mid
                    next_tp_r = min(abs(next_tp_val - entry) / risk, 1.5)
                    next_tp_label = 'tp_mid'
                else:
                    next_tp_val = tps_list[1] if tps_list and len(tps_list) > 1 else None
                    next_tp_r = min(abs(next_tp_val - entry) / risk, 2.5) if next_tp_val else 2.5
                    next_tp_label = 'tp2'
                next_tp_level = entry + next_tp_r * risk if direction == "long" else entry - next_tp_r * risk

                if direction == "long":
                    current_rr = (check_high - entry) / risk
                else:
                    current_rr = (entry - check_low) / risk
                new_highest = max(highest_rr, current_rr)

                # Check next TP hit (TP_mid for 3-TP, TP2 for 2-TP)
                next_tp_hit = False
                if direction == "long" and check_high >= next_tp_level:
                    next_tp_hit = True
                elif direction == "short" and check_low <= next_tp_level:
                    next_tp_hit = True

                # Check BE exit (price returned to entry)
                be_exit = False
                if direction == "long" and check_low <= entry:
                    be_exit = True
                elif direction == "short" and check_high >= entry:
                    be_exit = True

                # If both hit same candle, BE takes priority (conservative)
                if next_tp_hit and be_exit:
                    next_tp_hit = False

                if next_tp_hit:
                    if is_3tp_nm:
                        # 3-TP: TP_mid hit → outcome=tp_mid_hit, next phase waits TP_final
                        _pnl = round(tp1_r / 3 + next_tp_r / 3, 2)
                        await self.db.execute(
                            """UPDATE filtered_signals
                               SET outcome = 'tp_mid_hit', outcome_at = NOW(),
                                   outcome_price = $2, highest_rr = $3, pnl_pct = $4
                               WHERE id = $1""",
                            fs_id, next_tp_level, new_highest, _pnl,
                        )
                    else:
                        # 2-TP legacy: TP1 1/3 + TP2 2/3
                        _pnl = round(tp1_r / 3 + next_tp_r * 2 / 3, 2)
                        await self.db.execute(
                            """UPDATE filtered_signals
                               SET outcome = 'tp2_hit', outcome_at = NOW(),
                                   outcome_price = $2, highest_rr = $3, pnl_pct = $4
                               WHERE id = $1""",
                            fs_id, next_tp_level, new_highest, _pnl,
                        )
                elif be_exit:
                    # BE exit: 1/3 at TP1, 2/3 at entry
                    _pnl = round(tp1_r / 3, 2)
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET outcome = 'be_exit', outcome_at = NOW(),
                               outcome_price = $2, highest_rr = $3, pnl_pct = $4
                           WHERE id = $1""",
                        fs_id, entry, new_highest, _pnl,
                    )
                elif new_highest != highest_rr:
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET highest_rr = $2
                           WHERE id = $1""",
                        fs_id, new_highest,
                    )

            elif outcome == "tp_mid_hit":
                # 3-TP only: TP_mid hit, SL still at BE. Wait for TP_final or BE exit.
                cd = candle_hl.get(row["pair"], {})
                check_high = cd.get("high", price)
                check_low = cd.get("low", price)

                stored_tp1_r = abs(tp1 - entry) / risk if tp1 else 0.8
                tp1_r = min(stored_tp1_r, 0.8)
                tp_mid_r = 1.5  # fixed
                tps_list = tps
                tp_final_val = tps_list[2] if tps_list and len(tps_list) >= 3 else None
                tp_final_r = min(abs(tp_final_val - entry) / risk, 2.5) if tp_final_val else 2.5
                tp_final_level = entry + tp_final_r * risk if direction == "long" else entry - tp_final_r * risk

                if direction == "long":
                    current_rr = (check_high - entry) / risk
                else:
                    current_rr = (entry - check_low) / risk
                new_highest = max(highest_rr, current_rr)

                tp_final_hit = False
                if direction == "long" and check_high >= tp_final_level:
                    tp_final_hit = True
                elif direction == "short" and check_low <= tp_final_level:
                    tp_final_hit = True

                be_exit_mid = False
                if direction == "long" and check_low <= entry:
                    be_exit_mid = True
                elif direction == "short" and check_high >= entry:
                    be_exit_mid = True

                if tp_final_hit and be_exit_mid:
                    tp_final_hit = False  # BE priority

                if tp_final_hit:
                    # 3-TP all 3 legs: 1/3 at TP1 + 1/3 at TP_mid + 1/3 at TP_final
                    _pnl = round(tp1_r / 3 + tp_mid_r / 3 + tp_final_r / 3, 2)
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET outcome = 'tp2_hit', outcome_at = NOW(),
                               outcome_price = $2, highest_rr = $3, pnl_pct = $4
                           WHERE id = $1""",
                        fs_id, tp_final_level, new_highest, _pnl,
                    )
                elif be_exit_mid:
                    # 3-TP BE after TP_mid: TP1/3 + TP_mid/3 + last 1/3 at entry
                    _pnl = round(tp1_r / 3 + tp_mid_r / 3, 2)
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET outcome = 'breakeven_after_mid', outcome_at = NOW(),
                               outcome_price = $2, highest_rr = $3, pnl_pct = $4
                           WHERE id = $1""",
                        fs_id, entry, new_highest, _pnl,
                    )
                elif new_highest != highest_rr:
                    await self.db.execute(
                        """UPDATE filtered_signals
                           SET highest_rr = $2
                           WHERE id = $1""",
                        fs_id, new_highest,
                    )
          except Exception as e:
            logger.warning("filtered outcome row %s error: %s", row.get("id", "?"), e)
            continue

        # tp1_hit older than 7 days → assume BE exit (TP1 partial profit)
        await self.db.execute(
            """UPDATE filtered_signals
               SET outcome = 'be_exit', outcome_at = NOW()
               WHERE outcome = 'tp1_hit'
                 AND created_at < NOW() - INTERVAL '7 days'""",
        )

    async def _restore_signal_memory(self) -> None:
        """Restore signal cooldowns and duplicate detection from DB.

        Queries tracked_signals from the last DUPLICATE_MEMORY_HOURS so
        the bot remembers what it sent before a restart.
        """
        if not self.db or not self.db.is_connected:
            return

        try:
            rows = await self.db.fetch(
                """SELECT pair, direction, entry_price, stop_loss, strategy_name,
                          EXTRACT(EPOCH FROM signal_time) AS signal_epoch
                   FROM tracked_signals
                   WHERE signal_time > NOW() - INTERVAL '%s hours'
                   ORDER BY signal_time DESC""" % int(DUPLICATE_MEMORY_HOURS),
            )

            if not rows:
                return

            now = time.time()
            restored = 0

            for row in rows:
                pair = row["pair"]
                epoch = float(row["signal_epoch"])

                # Restore all recent signals per pair (list-based dedup)
                if pair not in self._signal_cooldowns or epoch > self._signal_cooldowns[pair]:
                    self._signal_cooldowns[pair] = epoch
                self._last_signal_levels.setdefault(pair, []).append({
                    "strategy": row["strategy_name"],
                    "direction": row["direction"],
                    "entry": float(row["entry_price"]),
                    "sl": float(row["stop_loss"]),
                    "time": epoch,
                })
                restored += 1

            if restored:
                logger.info(
                    "Restored signal memory: %d pairs from DB (last %dh)",
                    restored, DUPLICATE_MEMORY_HOURS,
                )
        except Exception as e:
            logger.warning("Failed to restore signal memory: %s", e)

    async def start(self) -> None:
        """Start the full scanner system."""
        logger.info("Starting MarketScanner...")

        # 1. Load configs
        self._load_configs()

        # 2. Load strategy (only needed for legacy/hybrid mode, PA Engine doesn't use it)
        strategy_name = self.config.get("active_strategy", "")
        if strategy_name:
            try:
                self.strategy = load_strategy(strategy_name)
            except ImportError as e:
                logger.warning("Strategy load failed, continuing without: %s", e)
                self.strategy = None
        else:
            self.strategy = None

        # 3. Init database (optional — falls back to JSON if no DATABASE_URL)
        try:
            from core.database import DatabaseManager
            self.db = DatabaseManager()
            if self.db.is_configured:
                connected = await self.db.connect()
                if connected:
                    await self.db.ensure_tables()
                else:
                    self.db = None
            else:
                self.db = None
        except Exception as e:
            logger.warning("Database init skipped: %s", e)
            self.db = None

        # 4. Init components
        await self._init_exchange()
        self._init_execution()
        await self._init_telegram()
        # 4b. Init dashboard + signal tracker
        try:
            from dashboard.signal_tracker import SignalTracker
            from dashboard.web_server import DashboardServer

            self.signal_tracker = SignalTracker(db=self.db, exchange=self.exchange, forex_exchange=self.forex_exchange)
            port = int(os.environ.get("PORT", 8080))
            self.dashboard_server = DashboardServer(
                db=self.db, signal_tracker=self.signal_tracker,
                scanner=self, port=port,
            )
            await self.dashboard_server.start()
        except Exception as e:
            logger.warning("Dashboard init failed (non-critical): %s", e)

        # 4c. Restore signal memory from DB (prevents duplicates after restart)
        await self._restore_signal_memory()

        # 4d. AI Health Check — AI yoksa uyar
        ai_cfg = self.config.get("ai", {})
        if ai_cfg.get("enabled"):
            try:
                from ai.llm_provider import get_provider
                _test_llm = get_provider(ai_cfg)
                _healthy = await _test_llm.health_check()
                if _healthy:
                    logger.info(
                        "AI baglantisi BASARILI (%s / %s)",
                        ai_cfg.get("provider", "?"), ai_cfg.get("model", "?"),
                    )
                else:
                    msg = "AI BAGLANTI HATASI — sinyal uretilemeyecek!"
                    logger.error(msg)
                    if self.telegram:
                        await self.telegram.send_message(f"⚠️ {msg}")
            except Exception as e:
                msg = f"AI BAGLANTI HATASI: {e}"
                logger.error(msg)
                if self.telegram:
                    await self.telegram.send_message(f"⚠️ {msg}")
        else:
            logger.warning("AI devre disi — sadece rule-based stratejiler calisacak")

        # 4e. Auto-trade initialization — set margin mode + leverage for all pairs
        auto_cfg = self.config.get("auto_trade", {})
        if auto_cfg.get("enabled") and self.exchange:
            at_leverage = auto_cfg.get("leverage", 20)
            at_margin = auto_cfg.get("margin_mode", "isolated")
            pairs = self._get_pairs()
            crypto_pairs = [p for p, t in pairs if t in ("crypto", "stocks")]
            logger.info(
                "Auto-trade init: setting %s %dx for %d pairs",
                at_margin, at_leverage, len(crypto_pairs),
            )
            init_ok = 0
            init_fail = 0
            for pair in crypto_pairs:
                try:
                    mm_ok = True
                    if hasattr(self.exchange, "set_margin_mode"):
                        mm_ok = await self.exchange.set_margin_mode(pair, at_margin)
                    if not mm_ok:
                        init_fail += 1
                        logger.warning("Auto-trade init: margin mode failed for %s — skipping leverage", pair)
                        await asyncio.sleep(0.1)
                        continue
                    await self.exchange.set_leverage(pair, at_leverage)
                    init_ok += 1
                except Exception as _ie:
                    init_fail += 1
                    logger.warning("Auto-trade init failed for %s: %s", pair, _ie)
                await asyncio.sleep(0.1)  # Rate limit
            logger.info(
                "Auto-trade init complete: %d ok, %d failed", init_ok, init_fail,
            )
            if self.telegram and init_fail > 0:
                await self.telegram.send_message(
                    f"\u26a0\ufe0f Auto-trade init: {init_ok} ok, {init_fail} failed ({at_margin} {at_leverage}x)"
                )

        self._running = True

        # 5. Warm up
        await self.warm_up()

        # 6. Run all loops concurrently
        try:
            loops = [
                self._analysis_loop(),
                self._monitor_loop(),
                self._position_monitor_loop(),
                self._connection_monitor_loop(),
                self._approval_cleanup_loop(),
            ]
            # Add pair fetch loop if auto_fetch is enabled
            if self.pair_fetcher:
                loops.append(self._pair_fetch_loop())

            # Daily market summary at 09:00 Istanbul
            loops.append(self._daily_summary_loop())

            # Signal outcome tracker for dashboard
            if self.signal_tracker:
                loops.append(self._signal_outcome_loop())

            await asyncio.gather(*loops)
        except asyncio.CancelledError:
            logger.info("Scanner cancelled")
        finally:
            await self.stop()

    async def stop(self) -> None:
        """Stop the scanner and all components."""
        self._running = False

        if self.pair_fetcher:
            self.pair_fetcher.stop()

        if self.telegram:
            await self.telegram.send_message("\U0001f6d1 TradeAI Bot durduruluyor...")
            await self.telegram.stop()

        if self.exchange:
            await self.exchange.disconnect()

        if self.db:
            await self.db.disconnect()

        logger.info("MarketScanner stopped")


def _dedupe_levels(levels: list[dict], min_gap_pct: float = 0.3) -> list[dict]:
    """Remove levels too close to each other (within min_gap_pct %)."""
    if not levels:
        return []
    result = [levels[0]]
    for lv in levels[1:]:
        too_close = False
        for existing in result:
            if existing["price"] > 0:
                gap_pct = abs(lv["price"] - existing["price"]) / existing["price"] * 100
                if gap_pct < min_gap_pct:
                    too_close = True
                    break
        if not too_close:
            result.append(lv)
    return result


async def main():
    """Entry point for running the scanner."""
    scanner = MarketScanner()
    try:
        await scanner.start()
    except KeyboardInterrupt:
        await scanner.stop()


if __name__ == "__main__":
    asyncio.run(main())
