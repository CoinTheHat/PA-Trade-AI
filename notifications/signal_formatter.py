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
    # PA Engine concept names
    "dragon_fruit": "Dragon Fruit",
    "liq_sweep_reversal": "Liq Sweep+Reversal",
    "ob_retest": "OB Retest",
    "qml_pattern": "QML Pattern",
    "breaker_retest": "Breaker Retest",
    "ftr_retest": "FTR Retest",
    "ote_retest": "OTE Retest",
    "tt3": "TT3 (Triple Tap)",
    "range_bounce": "Range Bounce",
    "failure_swing": "Failure Swing",
    "po3_amd": "PO3 (AMD)",
    "fvg_continuation": "FVG Continuation",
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

# Concept → Trade type mapping (Algola-style "Tip" field)
CONCEPT_TYPE_MAP = {
    "sweep_fvg": "D\u00f6n\u00fc\u015f (Reversal)",
    "sweep_mss_fvg": "D\u00f6n\u00fc\u015f (Reversal)",
    "fakey_reversal": "D\u00f6n\u00fc\u015f (Reversal)",
    "pa_fakey": "D\u00f6n\u00fc\u015f (Reversal)",
    "pa_qml": "D\u00f6n\u00fc\u015f (Reversal)",
    "unicorn": "D\u00f6n\u00fc\u015f (Reversal)",
    "unicorn_model": "D\u00f6n\u00fc\u015f (Reversal)",
    "trend_pullback": "Devam (Continuation)",
    "ftr_continuation": "Devam (FTR)",
    "fvg_continuation": "Devam (Continuation)",
    "pa_fvg_continuation": "Devam (Continuation)",
    "pa_pullback_confirmation": "Devam (Continuation)",
    "breakout_retest": "K\u0131r\u0131l\u0131m (Breakout)",
    "pa_breakout_retest": "K\u0131r\u0131l\u0131m (Breakout)",
    "po3_crypto": "PO3 (AMD)",
    "po3_forex": "PO3 (AMD)",
    "ob_fvg_confluence": "OB+FVG",
    "oi_divergence": "OI Diverjans",
    "vpoc_fvg_confluence": "VPOC+FVG",
    "funding_rate_squeeze": "Funding Squeeze",
    # PA Engine concepts
    "dragon_fruit": "D\u00f6n\u00fc\u015f (Dragon Fruit)",
    "liq_sweep_reversal": "D\u00f6n\u00fc\u015f (Sweep)",
    "ob_retest": "Devam (OB Retest)",
    "qml_pattern": "D\u00f6n\u00fc\u015f (QML)",
    "breaker_retest": "D\u00f6n\u00fc\u015f (Breaker)",
    "ftr_retest": "Devam (FTR)",
    "ote_retest": "Devam (OTE)",
    "tt3": "Dönüş (TT3)",
    "range_bounce": "Range (Bounce)",
    "failure_swing": "Dönüş (FS)",
    "po3_amd": "PO3 (AMD)",
}


def _grade(conf: int) -> str:
    """Confidence → letter grade."""
    if conf >= 80:
        return "A"
    if conf >= 65:
        return "B"
    if conf >= 50:
        return "C"
    return "D"


def _position_size_pct(conf: int) -> int:
    """Confidence → recommended position size percentage."""
    if conf >= 85:
        return 100
    if conf >= 75:
        return 75
    if conf >= 65:
        return 50
    return 25


def _progress_bar(conf: int, length: int = 10) -> str:
    """Confidence → emoji progress bar like ▓▓▓▓▓▓░░░░."""
    filled = round(conf / 100 * length)
    return "▓" * filled + "░" * (length - filled)


def _trend_label(trend_int: int) -> tuple[str, str]:
    """Trend int → (Turkish label, emoji)."""
    return {
        1: ("Yukar\u0131", "\U0001f4c8"),
        -1: ("A\u015fa\u011f\u0131", "\U0001f4c9"),
        0: ("Yatay", "\U0001f4ca"),
    }.get(trend_int, ("Yatay", "\U0001f4ca"))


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
    """Format a trading signal — Algola-style Telegram message.

    Returns:
        (message_text, inline_keyboard)
    """
    pair_clean = signal.pair.replace("/", "")
    dir_emoji = "\U0001f7e2" if signal.direction == "long" else "\U0001f534"
    dir_text = "LONG (Al\u0131\u015f)" if signal.direction == "long" else "SHORT (Sat\u0131\u015f)"

    conf = signal.confidence_score
    grade = _grade(conf)
    meta = signal.metadata or {}

    entry_p = _fmt_price(signal.entry_price)
    sl_p = _fmt_price(signal.stop_loss)
    tp_for_rr = signal.take_profit[min(1, len(signal.take_profit) - 1)] if signal.take_profit else 0
    rr = _calc_rr(signal.entry_price, signal.stop_loss, tp_for_rr) if signal.take_profit else 0

    # SL percentage
    sl_pct = abs(signal.entry_price - signal.stop_loss) / signal.entry_price * 100

    # Trade type from concept
    concept_id = meta.get("best_concept", "") or meta.get("concept", "")
    if not concept_id:
        sn = signal.strategy_name or ""
        if sn.startswith("AI ("):
            concept_id = sn[4:-1] if sn.endswith(")") else sn[4:]
        elif sn.startswith("PA ("):
            concept_id = sn[4:-1] if sn.endswith(")") else sn[4:]
        else:
            concept_id = sn
    concept_display = CONCEPT_DISPLAY.get(concept_id, concept_id.replace("_", " ").title())
    trade_type = CONCEPT_TYPE_MAP.get(concept_id, "Analiz")

    # TP lines with R multiples and instructions
    tp_lines = []
    for i, tp in enumerate(signal.take_profit[:2], 1):
        tp_pct = abs(tp - signal.entry_price) / signal.entry_price * 100
        tp_rr = _calc_rr(signal.entry_price, signal.stop_loss, tp)
        instruction = "%50 kapat" if i == 1 else "kalan trailing stop"
        tp_lines.append(
            f"Hedef {i} (TP{i}): {_fmt_price(tp)} ({tp_rr:.1f}R %{tp_pct:.2f}) \u2014 {instruction}"
        )

    # Regime: BTC trend + Pair trend
    btc_label, btc_emoji = _trend_label(meta.get("btc_trend", 0))
    pair_label, pair_emoji = _trend_label(meta.get("pair_trend", 0))
    bias_alignment = meta.get("bias_alignment", 0)

    # AI commentary as bullet points
    ai_block = ""
    if signal.ai_analysis:
        text = signal.ai_analysis.get("analysis", "") or signal.ai_analysis.get("commentary", "")
        if text:
            sentences = [s.strip() for s in text.replace(". ", ".\n").split("\n") if s.strip()]
            labels = ["Genel y\u00f6n", "Sebep", "Plan", "Dikkat"]
            bullets = []
            for idx, sent in enumerate(sentences[:4]):
                lbl = labels[idx] if idx < len(labels) else ""
                bullets.append(f"\u2022 {lbl}: {sent}" if lbl else f"\u2022 {sent}")
            ai_block = "\n\U0001f680 <b>AI Yorumu:</b>\n" + "\n".join(bullets) + "\n"

    # Position size and progress bar
    size_pct = _position_size_pct(conf)
    bar = _progress_bar(conf)

    # PA Engine detection
    is_pa = meta.get("pa_engine", False)
    disclaimer = (
        f"\u26a0\ufe0f <i>PA motorunun sinyal ko\u015fullar\u0131 kar\u015f\u0131lanm\u0131\u015ft\u0131r. "
        f"\u0130\u015flem kararlar\u0131n\u0131z\u0131 kendi sorumlulu\u011funuzda verin.</i>"
        if is_pa else
        f"\u26a0\ufe0f <i>\u0130\u015flem kararlar\u0131n\u0131z\u0131 kendi sorumlulu\u011funuzda verin.</i>"
    )

    # Timeframe display
    TF_DISPLAY = {
        "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
        "1h": "1h", "2h": "2h", "4h": "4h", "6h": "6h", "8h": "8h",
        "12h": "12h", "1d": "1D", "1w": "1W",
    }
    tf_display = TF_DISPLAY.get(signal.timeframe, signal.timeframe)

    # Build message — Algola style
    message = (
        f"\U0001f514 <b>Yeni Sinyal Tespit Edildi!</b>\n"
        f"\n"
        f"{dir_emoji} <b>{pair_clean} ({tf_display}) {dir_text}</b>\n"
        f"\U0001f4ca Derece: <b>{grade}</b> | R:R: <b>{rr:.2f}R</b> | Boyut: <b>%{size_pct}</b>\n"
        f"{bar}  Skor: <b>{conf}/100</b>\n"
        f"\U0001f4cb Tip: <b>{trade_type}</b> | Konsept: <b>{concept_display}</b>\n"
        f"\n"
        f"Giri\u015f: {entry_p}\n"
        f"Zarar durdur: {sl_p} ({sl_pct:.2f}%)\n"
        + "\n".join(tp_lines) + "\n"
        f"\n"
        f"Rejim: BTC {btc_label} {btc_emoji} | Pair {pair_label} {pair_emoji}\n"
        f"Bias Uyumu: <b>{bias_alignment}/4</b>\n"
        f"{ai_block}"
        f"\n"
        f"{disclaimer}"
    )

    # Inline keyboard
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "\u2705 Pozisyon A\u00e7", callback_data=f"approve_{signal.pair}_{signal.direction}"
                ),
            ],
            [
                InlineKeyboardButton(
                    "\U0001f50d Detayl\u0131 Analiz", callback_data=f"detail_{signal.pair}_{signal.direction}_{signal.timeframe}"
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
