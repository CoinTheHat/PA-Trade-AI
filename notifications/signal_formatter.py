"""
Signal Formatter — formats trading signals for Telegram messages.

Rich formatting with emojis, inline keyboards, and AI analysis blocks.
"""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from core.signal_engine import Signal

# Strategy display names for Telegram messages
STRATEGY_DISPLAY = {
    "sweep_mss_fvg": "Sweep+MSS+FVG",
    "unicorn_model": "Unicorn",
    "po3_forex": "PO3 Forex",
    "po3_crypto": "PO3 Crypto",
    "silver_bullet": "Silver Bullet",
    "ob_fvg_confluence": "OB+FVG Confluence",
    "trend_pullback": "Trend Pullback",
    "vpoc_fvg_confluence": "VPOC+FVG",
    "funding_rate_squeeze": "Funding Squeeze",
    "oi_divergence": "OI Divergence",
    "VpocFvgConfluence": "VPOC+FVG",
    "FundingRateSqueeze": "Funding Squeeze",
    "OiDivergence": "OI Divergence",
}

# AI concept display names (for ai_only mode)
CONCEPT_DISPLAY = {
    "sweep_fvg": "Sweep+FVG",
    "po3_crypto": "PO3 Crypto",
    "trend_pullback": "Trend Pullback",
    "fvg_continuation": "FVG Continuation",
    "fakey_reversal": "Fakey Reversal",
    "breakout_retest": "Breakout+Retest",
    "oi_divergence": "OI Divergence",
    "unicorn": "Unicorn",
    "pa_qml": "QML",
    "pa_fakey": "PA Fakey",
    "pa_breakout_retest": "PA Breakout+Retest",
    "pa_fvg_continuation": "PA FVG Cont.",
    "pa_pullback_confirmation": "PA Pullback",
}

# Bonus labels for confidence breakdown display
_BONUS_LABELS = {
    "kill_zone_bonus": "Kill Zone",
    "htf_confluence_bonus": "HTF Conf",
    "multi_tf_alignment_bonus": "TF Uyum",
    "multi_model_bonus": "Multi-Model",
    "fvg_ob_overlap_bonus": "FVG+OB",
    "recent_sweep_bonus": "Sweep",
    "high_volume_bonus": "Hacim",
    "multi_tf_conflict_penalty": "TF Çelişki",
    "funding_extreme_bonus": "Funding",
    "oi_divergence_bonus": "OI Div",
    "vpoc_confluence_bonus": "VPOC",
}


def _fmt_price(price: float) -> str:
    """Smart price formatting — dynamic decimals for micro-cap coins."""
    if price >= 10000:
        return f"${price:,.1f}"
    elif price >= 100:
        return f"${price:,.2f}"
    elif price >= 1:
        return f"${price:,.4f}"
    elif price >= 0.01:
        return f"${price:,.4f}"
    elif price > 0:
        import math
        sig = -int(math.floor(math.log10(price))) + 1
        return f"${price:,.{sig}f}"
    else:
        return f"${price:,.6f}"


def _calc_rr(entry: float, sl: float, tp: float) -> float:
    """Calculate R:R ratio."""
    risk = abs(entry - sl)
    if risk == 0:
        return 0
    return abs(tp - entry) / risk


def format_signal(signal: Signal) -> tuple[str, InlineKeyboardMarkup]:
    """Format a trading signal — clean Algola-style Telegram message.

    Returns:
        (message_text, inline_keyboard)
    """
    pair_clean = signal.pair.replace("/", "")
    dir_emoji = "\U0001f7e2" if signal.direction == "long" else "\U0001f534"
    dir_text = "LONG (Alış)" if signal.direction == "long" else "SHORT (Satış)"

    conf = signal.confidence_score
    score_emoji = "\U0001f7e2" if conf >= 85 else "\U0001f7e1" if conf >= 75 else "\U0001f534"

    entry_p = _fmt_price(signal.entry_price)
    sl_p = _fmt_price(signal.stop_loss)
    rr = _calc_rr(signal.entry_price, signal.stop_loss, signal.take_profit[-1]) if signal.take_profit else 0

    # SL percentage
    sl_pct = abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100

    # TP lines
    tp_lines = []
    for i, tp in enumerate(signal.take_profit[:2], 1):
        tp_pct = abs(tp - signal.entry_price) / signal.entry_price * 100
        tp_lines.append(f"Hedef {i}: {_fmt_price(tp)} ({tp_pct:.2f}%)")

    # Strategy / Concept display name
    strat_name = STRATEGY_DISPLAY.get(signal.strategy_name, signal.strategy_name or "?")
    # AI concept signals come as "AI (concept_id)" — resolve concept display name
    if strat_name.startswith("AI ("):
        concept_id = strat_name[4:-1] if strat_name.endswith(")") else strat_name[4:]
        concept_label = CONCEPT_DISPLAY.get(concept_id, concept_id)
        strat_name = f"AI \u2022 {concept_label}"

    # Confidence breakdown — compact, only active bonuses
    breakdown_parts = []
    bd = signal.confidence_breakdown or {}
    base = bd.get("base_score", 0)
    if base:
        breakdown_parts.append(f"Baz: {int(base)}")
    for key, label in _BONUS_LABELS.items():
        val = bd.get(key, 0)
        if val and val > 0:
            breakdown_parts.append(f"{label}: +{int(val)}")
        elif val and val < 0:
            breakdown_parts.append(f"{label}: {int(val)}")
    breakdown_line = " | ".join(breakdown_parts) if breakdown_parts else ""

    # AI commentary
    ai_line = ""
    if signal.ai_analysis:
        text = signal.ai_analysis.get("analysis", "")
        if text:
            text = text[:300] + "..." if len(text) > 300 else text
            ai_line = f"\n\U0001f9e0 <b>AI Yorumu:</b>\n<i>{text}</i>\n"

    # Market state line
    market_state = signal.metadata.get("market_state", "")
    market_state_line = ""
    if market_state:
        state_emoji = {"YUKARI": "\U0001f7e2", "ASAGI": "\U0001f534", "YATAY": "\U0001f7e1"}.get(market_state, "\u26aa")
        market_state_line = f"{state_emoji} Piyasa: <b>{market_state}</b>"

    # RSI line
    rsi_val = signal.metadata.get("rsi")
    rsi_line = ""
    if rsi_val is not None:
        rsi_label = "Aşırı Alım" if rsi_val >= 70 else "Aşırı Satım" if rsi_val <= 30 else "Nötr"
        rsi_line = f"\U0001f4c8 RSI: <b>{rsi_val:.1f}</b> ({rsi_label})"

    # Indicators block (market state + RSI on same section)
    indicators_block = ""
    indicator_parts = [p for p in [market_state_line, rsi_line] if p]
    if indicator_parts:
        indicators_block = " | ".join(indicator_parts) + "\n"

    # Build message — Algola style
    message = (
        f"{dir_emoji} <b>{pair_clean} {dir_text}</b>\n"
        f"\u23f0 {signal.timeframe.upper()} grafik\n"
        f"{score_emoji} Güven: <b>{conf}/100</b> | R:R: <b>{rr:.2f}</b>\n"
        f"\n"
        f"\U0001f3af {'Konsept' if signal.metadata.get('ai_first') else 'Strateji'}: <b>{strat_name}</b>\n"
        + (f"\U0001f4ca {breakdown_line}\n" if breakdown_line else "")
        + (indicators_block if indicators_block else "")
        + f"\n"
        f"Giriş: {entry_p}\n"
        f"Stop: {sl_p} ({sl_pct:.2f}%)\n"
        + "\n".join(tp_lines) + "\n"
        f"{ai_line}"
        f"\n"
        f"\u26a0\ufe0f <i>İşlem kararlarınızı kendi sorumluluğunuzda verin.</i>"
    )

    # Inline keyboard
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "\u2705 Pozisyon Aç", callback_data=f"approve_{signal.pair}_{signal.direction}"
                ),
            ],
            [
                InlineKeyboardButton(
                    "\U0001f50d Detaylı Analiz", callback_data=f"detail_{signal.pair}_{signal.direction}_{signal.timeframe}"
                ),
            ],
        ]
    )

    return message, keyboard


def format_position_summary(positions: list[dict]) -> str:
    """Format position summary for /positions command."""
    if not positions:
        return "\U0001f4ad Açık pozisyon yok."

    lines = ["\U0001f4ca <b>Açık Pozisyonlar</b>\n"]

    total_pnl = 0.0
    for pos in positions:
        emoji = "\U0001f7e2" if pos["side"] == "long" else "\U0001f534"
        pnl = pos.get("pnl", 0)
        total_pnl += pnl
        pnl_emoji = "\U0001f4c8" if pnl >= 0 else "\U0001f4c9"

        lines.append(
            f"{emoji} <b>{pos['symbol']}</b> {pos['side'].upper()}\n"
            f"  Giriş: {pos['entry']:.4f}\n"
            f"  Miktar: {pos['amount']:.4f}\n"
            f"  PnL: {pnl_emoji} {pnl:.2f} USDT\n"
            f"  Leverage: {pos.get('leverage', 1)}x\n"
        )

    pnl_emoji = "\U0001f4c8" if total_pnl >= 0 else "\U0001f4c9"
    lines.append(f"\n{pnl_emoji} <b>Toplam PnL: {total_pnl:.2f} USDT</b>")

    return "\n".join(lines)


def format_daily_stats(stats: dict) -> str:
    """Format daily stats for /stats command."""
    if stats.get("trade_count", 0) == 0:
        return "\U0001f4ad Bugün işlem yapılmadı."

    wr = stats.get("win_rate", 0)
    wr_emoji = "\U0001f3c6" if wr >= 60 else "\u26a0\ufe0f" if wr >= 40 else "\U0001f6a8"

    pnl = stats.get("total_pnl", 0)
    pnl_emoji = "\U0001f4c8" if pnl >= 0 else "\U0001f4c9"

    return (
        f"\U0001f4ca <b>Günlük İstatistikler</b>\n"
        f"  Tarih: {stats.get('date', '-')}\n"
        f"\n"
        f"  İşlem Sayısı: {stats['trade_count']}\n"
        f"  Kazanç: {stats['wins']} | Kayıp: {stats['losses']}\n"
        f"  {wr_emoji} Win Rate: %{wr:.1f}\n"
        f"  {pnl_emoji} Toplam PnL: {pnl:.2f} USDT\n"
        f"  Ort. R:R: {stats.get('avg_rr', 0):.1f}\n"
    )


def format_balance(balance: dict) -> str:
    """Format balance for /balance command."""
    return (
        f"\U0001f4b0 <b>Bakiye</b>\n"
        f"  Toplam: {balance.get('total', 0):.2f} {balance.get('currency', 'USDT')}\n"
        f"  Kullanılabilir: {balance.get('free', 0):.2f}\n"
        f"  Kullanımda: {balance.get('used', 0):.2f}\n"
    )


def format_trade_history(trades: list[dict], limit: int = 10) -> str:
    """Format trade history for /history command."""
    if not trades:
        return "\U0001f4ad İşlem geçmişi boş."

    lines = ["\U0001f4dc <b>İşlem Geçmişi</b>\n"]

    for trade in trades[-limit:]:
        emoji = "\U0001f7e2" if trade["direction"] == "long" else "\U0001f534"
        pnl = trade.get("pnl", 0) or 0
        result_emoji = "\u2705" if pnl > 0 else "\u274c"

        lines.append(
            f"{emoji} {trade['pair']} {trade['direction'].upper()} "
            f"| {result_emoji} PnL: {pnl:.2f} ({trade.get('pnl_pct', 0):.1f}%) "
            f"| R:R: {trade.get('risk_reward', 0):.1f}"
        )

    return "\n".join(lines)


def format_leverage_keyboard(pair: str, direction: str) -> InlineKeyboardMarkup:
    """Create leverage selection keyboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("1x", callback_data=f"lev_1_{pair}_{direction}"),
                InlineKeyboardButton("3x", callback_data=f"lev_3_{pair}_{direction}"),
                InlineKeyboardButton("5x", callback_data=f"lev_5_{pair}_{direction}"),
            ],
            [
                InlineKeyboardButton("10x", callback_data=f"lev_10_{pair}_{direction}"),
                InlineKeyboardButton("20x", callback_data=f"lev_20_{pair}_{direction}"),
            ],
            [
                InlineKeyboardButton("\u274c İptal", callback_data=f"cancel_{pair}_{direction}"),
            ],
        ]
    )


def format_amount_keyboard(pair: str, direction: str, leverage: int) -> InlineKeyboardMarkup:
    """Create amount selection keyboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "%5", callback_data=f"amt_5_{leverage}_{pair}_{direction}"
                ),
                InlineKeyboardButton(
                    "%10", callback_data=f"amt_10_{leverage}_{pair}_{direction}"
                ),
                InlineKeyboardButton(
                    "%25", callback_data=f"amt_25_{leverage}_{pair}_{direction}"
                ),
            ],
            [
                InlineKeyboardButton(
                    "%50", callback_data=f"amt_50_{leverage}_{pair}_{direction}"
                ),
                InlineKeyboardButton(
                    "%100", callback_data=f"amt_100_{leverage}_{pair}_{direction}"
                ),
            ],
            [
                InlineKeyboardButton(
                    "\u2b05 Geri", callback_data=f"back_lev_{pair}_{direction}"
                ),
                InlineKeyboardButton(
                    "\u274c İptal", callback_data=f"cancel_{pair}_{direction}"
                ),
            ],
        ]
    )


def format_confirmation(
    signal: Signal, leverage: int, amount_pct: int, balance: float
) -> tuple[str, InlineKeyboardMarkup]:
    """Format final confirmation message with summary."""
    direction_emoji = "\U0001f7e2" if signal.direction == "long" else "\U0001f534"
    amount_usdt = balance * (amount_pct / 100)

    # Simplified liquidation estimate
    if signal.direction == "long":
        liq_price = signal.entry_price * (1 - (1 / leverage) * 0.9)
    else:
        liq_price = signal.entry_price * (1 + (1 / leverage) * 0.9)

    # Expected PnL at TP1
    tp1 = signal.take_profit[0] if signal.take_profit else signal.entry_price
    if signal.direction == "long":
        expected_pnl_pct = ((tp1 - signal.entry_price) / signal.entry_price) * 100 * leverage
    else:
        expected_pnl_pct = ((signal.entry_price - tp1) / signal.entry_price) * 100 * leverage
    expected_pnl = amount_usdt * (expected_pnl_pct / 100)

    # Max loss
    if signal.direction == "long":
        max_loss_pct = ((signal.entry_price - signal.stop_loss) / signal.entry_price) * 100 * leverage
    else:
        max_loss_pct = ((signal.stop_loss - signal.entry_price) / signal.entry_price) * 100 * leverage
    max_loss = amount_usdt * (max_loss_pct / 100)

    message = (
        f"{direction_emoji} <b>EMİR ONAYI</b>\n"
        f"{'=' * 30}\n"
        f"\n"
        f"  Pair: {signal.pair}\n"
        f"  Yön: {signal.direction.upper()}\n"
        f"  Giriş: {signal.entry_price:.4f}\n"
        f"  SL: {signal.stop_loss:.4f}\n"
        f"  TP1: {tp1:.4f}\n"
        f"\n"
        f"  Leverage: {leverage}x\n"
        f"  Miktar: %{amount_pct} ({amount_usdt:.2f} USDT)\n"
        f"  Likidasyon: ~{liq_price:.4f}\n"
        f"\n"
        f"  \U0001f4c8 Beklenen Kar (TP1): +{expected_pnl:.2f} USDT (+%{expected_pnl_pct:.1f})\n"
        f"  \U0001f4c9 Maks Zarar (SL): -{abs(max_loss):.2f} USDT (-%{abs(max_loss_pct):.1f})\n"
        f"\n"
        f"\u26a0\ufe0f Emri göndermek istiyor musunuz?"
    )

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "\U0001f680 GÖNDER",
                    callback_data=f"exec_{leverage}_{amount_pct}_{signal.pair}_{signal.direction}",
                ),
                InlineKeyboardButton(
                    "\u274c IPTAL",
                    callback_data=f"cancel_{signal.pair}_{signal.direction}",
                ),
            ]
        ]
    )

    return message, keyboard
