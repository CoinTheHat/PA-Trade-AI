"""
PA Engine signal generator for backtest replay.

Mirrors the PA Engine path in scanner/market_scanner.py:scan_pair()
without any exchange, Telegram, or DB dependencies.
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Optional

from core.signal_engine import run_core_analysis, Signal
from core.pa_engine import PAEngine
from core.risk_manager import validate_trade


# Zone dedup window — aligned with live ZONE_DEDUP_HOURS
_ZONE_DEDUP_HOURS = 6


def _zone_fingerprint(zone, concept: str = "") -> str:
    """Create a unique key for a zone — aligned with live zone dedup format.

    Live format: {concept}|{direction}|{zone_top:.6g}|{zone_bottom:.6g}
    """
    c = concept or zone.zone_type
    return f"{c}|{zone.direction}|{float(zone.top):.6g}|{float(zone.bottom):.6g}"


def make_concept_generator(concept: str | list[str] | None = None):
    """Return a pa_signal_generator locked to concept(s) (or all if None).

    Tracks used zones so the same OB/zone is only traded once within the
    dedup window (6h, aligned with live ZONE_DEDUP_HOURS).
    """
    used_zones: dict[str, datetime] = {}  # fingerprint → bar timestamp
    async def _generator(
        df_dict: dict,
        strategy=None,
        config: dict | None = None,
        risk_config: dict | None = None,
        account_state: dict | None = None,
        force_entry: bool = False,
        ai_config: dict | None = None,
    ) -> Optional[Signal]:
        # Get current bar time for zone expiry
        config = config or {}
        tf_cfg = config.get("timeframes", {})
        ltf = tf_cfg.get("ltf", "15m")
        ltf_df = df_dict.get(ltf)
        bar_time = ltf_df.index[-1] if ltf_df is not None and len(ltf_df) > 0 else datetime.now(timezone.utc)

        # Purge expired zones (older than dedup window)
        cutoff = bar_time - timedelta(hours=_ZONE_DEDUP_HOURS)
        expired = [fp for fp, ts in used_zones.items() if ts < cutoff]
        for fp in expired:
            del used_zones[fp]

        return await pa_signal_generator(
            df_dict, strategy, config, risk_config,
            account_state, force_entry, ai_config,
            concept_filter=concept,
            used_zones=used_zones,
            bar_time=bar_time,
        )

    return _generator


async def pa_signal_generator(
    df_dict: dict,
    strategy=None,
    config: dict | None = None,
    risk_config: dict | None = None,
    account_state: dict | None = None,
    force_entry: bool = False,
    ai_config: dict | None = None,
    concept_filter: str | None = None,
    used_zones: dict | None = None,
    bar_time: datetime | None = None,
) -> Optional[Signal]:
    """Generate a signal using PA Engine — same logic as scan_pair().

    This is the missing `generate_signal` callable that SystemBacktester expects.

    If *concept_filter* is set, only that single concept will be evaluated.
    """
    config = config or {}
    if concept_filter:
        if isinstance(concept_filter, list):
            config = {**config, "active_concepts": concept_filter}
        else:
            config = {**config, "active_concepts": [concept_filter]}
    risk_config = risk_config or {}
    pair = config.get("current_pair", "BTC/USDT")
    market_type = config.get("market_type", "crypto")
    tf_cfg = config.get("timeframes", {})
    ltf = tf_cfg.get("ltf", "15m")

    # Run core analysis on each timeframe
    for tf_key, tf_df in df_dict.items():
        if tf_df is not None and len(tf_df) > 0:
            run_core_analysis(tf_df, timeframe=tf_key)

    # BTC 4H for correlation scoring (crypto only) — mirrors live scan_pair()
    btc_df = None
    pair_norm = pair.replace("/", "").upper()
    raw_btc_df = config.get("_btc_4h_df")
    if market_type == "crypto" and raw_btc_df is not None:
        ltf_df = df_dict.get(ltf)
        if ltf_df is not None and len(ltf_df) > 0:
            last_time = ltf_df.index[-1]
            btc_windowed = raw_btc_df[raw_btc_df.index <= last_time].tail(300)
            if len(btc_windowed) > 20:
                run_core_analysis(btc_windowed, swing_length=5, timeframe="4h")
                btc_df = btc_windowed

    # PA Engine scan
    pa_engine = PAEngine(config, risk_config)
    pa_result = pa_engine.scan(df_dict, pair, market_type, btc_df=btc_df)

    if not pa_result.best_match:
        return None

    # ── One-trade-per-zone: skip if this zone was recently traded ──
    match = pa_result.best_match
    if used_zones is not None:
        fp = _zone_fingerprint(match.primary_zone, match.concept_name)
        if fp in used_zones:
            # Try next best match that hasn't been used
            match = None
            for m in pa_result.matches:
                mfp = _zone_fingerprint(m.primary_zone, m.concept_name)
                if mfp not in used_zones:
                    match = m
                    break
            if match is None:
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
            "zone_timeframe": getattr(match.primary_zone, "timeframe", ltf),
            "market_entry": match.metadata.get("market_entry", False),
        },
    )

    # Risk gate — skip in backtest mode to measure raw strategy performance.
    # The backtester already tracks PnL, equity curve, and drawdown independently.
    skip_risk_gate = config.get("_backtest_mode", False)
    if account_state and not force_entry and not skip_risk_gate:
        rr_idx = min(1, len(signal.take_profit) - 1) if signal.take_profit else 0
        tp_for_gate = signal.take_profit[rr_idx] if signal.take_profit else signal.entry_price
        tv = validate_trade(
            entry_price=signal.entry_price,
            stop_loss=signal.stop_loss,
            take_profit=tp_for_gate,
            account_balance=account_state.get("balance", 0),
            open_trades=account_state.get("open_trades", 0),
            daily_pnl_pct=account_state.get("daily_pnl_pct", 0),
            current_drawdown_pct=account_state.get("drawdown_pct", 0),
            risk_config=risk_config,
            leverage=risk_config.get("default_leverage", 1),
        )
        if not tv.is_valid:
            return None

    # TP1 cap at 1.5R is now applied in pa_engine._cap_take_profits()

    # Min stop distance filter — concept matchers already enforce ATR-based
    # risk floors (e.g. risk >= 0.3*ATR).  A fixed 0.5% was too strict for
    # BTC at high prices ($85k → 0.5% = $425, but valid OB stops are $150-300).
    # Lowered to 0.15% crypto / 0.05% forex — just above spread+slippage noise.
    if not force_entry:
        stop_dist_pct = abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100
        min_stop_pct = 0.05 if market_type == "forex" else 0.15
        if stop_dist_pct < min_stop_pct:
            return None

    # Mark zone as used with timestamp (after all filters pass)
    if used_zones is not None:
        _bt = bar_time or datetime.now(timezone.utc)
        used_zones[_zone_fingerprint(match.primary_zone, match.concept_name)] = _bt

    return signal
