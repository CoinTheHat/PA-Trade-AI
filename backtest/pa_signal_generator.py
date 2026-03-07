"""
PA Engine signal generator for backtest replay.

Mirrors the PA Engine path in scanner/market_scanner.py:scan_pair()
without any exchange, Telegram, or DB dependencies.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from core.signal_engine import run_core_analysis, Signal
from core.pa_engine import PAEngine
from core.risk_manager import validate_trade


def make_concept_generator(concept: str | None = None):
    """Return a pa_signal_generator locked to a single concept (or all if None)."""

    async def _generator(
        df_dict: dict,
        strategy=None,
        config: dict | None = None,
        risk_config: dict | None = None,
        account_state: dict | None = None,
        force_entry: bool = False,
        ai_config: dict | None = None,
    ) -> Optional[Signal]:
        return await pa_signal_generator(
            df_dict, strategy, config, risk_config,
            account_state, force_entry, ai_config,
            concept_filter=concept,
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
) -> Optional[Signal]:
    """Generate a signal using PA Engine — same logic as scan_pair().

    This is the missing `generate_signal` callable that SystemBacktester expects.

    If *concept_filter* is set, only that single concept will be evaluated.
    """
    config = config or {}
    if concept_filter:
        config = {**config, "active_concepts": [concept_filter]}
    risk_config = risk_config or {}
    pair = config.get("current_pair", "BTC/USDT")
    market_type = config.get("market_type", "crypto")
    tf_cfg = config.get("timeframes", {})
    ltf = tf_cfg.get("ltf", "15m")

    # Run core analysis on each timeframe
    for tf_key, tf_df in df_dict.items():
        if tf_df is not None and len(tf_df) > 0:
            run_core_analysis(tf_df)

    # PA Engine scan
    pa_engine = PAEngine(config, risk_config)
    pa_result = pa_engine.scan(df_dict, pair, market_type)

    if not pa_result.best_match:
        return None

    match = pa_result.best_match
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
        },
    )

    # Risk gate (same as scan_pair)
    if account_state and not force_entry:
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

    # Min stop distance filter
    if not force_entry:
        stop_dist_pct = abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100
        min_stop_pct = 0.1 if market_type == "forex" else 0.5
        if stop_dist_pct < min_stop_pct:
            return None

    return signal
