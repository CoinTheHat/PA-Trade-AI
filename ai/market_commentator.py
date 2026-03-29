"""
Market Commentator — AI-powered signal commentary and market overview.

Provides:
- Signal commentary for Telegram (post-signal, PA Engine)
- Daily summary
- Market overview
"""

from typing import Optional

from core.utils import get_logger
from ai.llm_provider import LLMProvider

logger = get_logger(__name__)


COMMENTARY_SYSTEM = (
    "Sen ICT/SMC uzmanısın. Sinyal için setup'a özel, teknik yorum yaz.\n"
    "Kurallar:\n"
    "- Türkçe, düz metin, JSON yazma\n"
    "- 4 cümle yaz: 1) Ne oldu (price action), 2) Neden giriş, 3) Plan, 4) Dikkat\n"
    "- Generic yorum yazma ('trend destekliyor', 'skor yüksek' gibi). Spesifik ol.\n"
    "- Fiyat seviyelerini kullan. Invalidation seviyesini mutlaka belirt.\n"
    "- ICT terimleri kullan: displacement, FVG, OB, sweep, BOS, CHoCH, mitigation"
)

# Konsept-özel ICT açıklamaları — LLM'ye setup bağlamı vermek için
_CONCEPT_CONTEXT = {
    "displacement_ob": (
        "Displacement candle (güçlü momentum mumu) oluştu, açık fiyatından OB bölgesi "
        "belirlendi. Fiyat bu OB'ye geri çekildiğinde giriş yapılıyor."
    ),
    "fvg_retrace": (
        "BOS/CHoCH sonrası Fair Value Gap (FVG) oluştu. Fiyat FVG'nin CE (orta noktası) "
        "seviyesine retrace yaptığında giriş yapılıyor."
    ),
    "ob_retest": (
        "Order Block (kurumsal birikim/dağıtım bölgesi) tespit edildi. Fiyat OB'nin "
        "proximal edge'ine geri döndüğünde giriş yapılıyor."
    ),
    "liq_sweep_cisd": (
        "Equal High/Low'lar sweep edildi, ardından CISD (Change in State of Delivery) "
        "oluştu. Oluşan FVG'nin CE'sine retrace'de giriş yapılıyor."
    ),
}


async def generate_signal_commentary(
    llm: LLMProvider,
    pair: str,
    signal_data: dict,
) -> str:
    """Generate a short commentary for a signal (for Telegram)."""
    prompt = (
        f"Kısa bir market yorumu yaz (max 3 cümle, düz metin, JSON yazma):\n"
        f"Pair: {pair}\n"
        f"Yön: {signal_data.get('direction', '?')}\n"
        f"Trend: {_format_trend(signal_data.get('htf_trend', 0))}\n"
        f"Sweep: {'Evet' if signal_data.get('sweep_occurred') else 'Hayır'}\n"
        f"Kill Zone: {signal_data.get('kill_zone', 'none')}\n"
    )

    try:
        return await llm.generate(prompt, system=COMMENTARY_SYSTEM, max_tokens=200)
    except Exception as e:
        logger.error("Commentary generation failed: %s", e)
        return ""


async def generate_commentary_text(
    llm: LLMProvider,
    pair: str,
    signal,
    pa_result,
    match_override=None,
) -> str:
    """Generate Turkish commentary for a PA Engine signal.

    Called AFTER the PA Engine produces a signal — AI only writes the commentary,
    it does NOT decide entry/SL/TP.

    Args:
        match_override: If provided, use this ConceptMatch instead of pa_result.best_match.
                       Useful for generating commentary for the 2nd-best match in dual-setup mode.
    """
    match = match_override if match_override is not None else pa_result.best_match
    if match is None:
        return ""

    ctx = pa_result.market_context
    confluences = ", ".join(z.zone_type.upper() for z in match.confluence_zones[:3]) or "Yok"

    # Konsept-özel bağlam
    concept_ctx = _CONCEPT_CONTEXT.get(match.concept_name, "")

    # Skor detayları
    breakdown = match.metadata.get("score_breakdown", {})
    breakdown_str = ", ".join(
        f"{k}: {v}" for k, v in breakdown.items()
        if k not in ("rejected", "total") and v
    ) or "Yok"

    prompt = (
        f"Sinyal detayları:\n"
        f"Pair: {pair} | Yön: {match.direction.upper()} | Konsept: {match.concept_name}\n"
        f"Giriş: {match.entry_price:.6g} | SL (invalidation): {match.stop_loss:.6g}\n"
        f"TP: {', '.join(f'{t:.6g}' for t in match.take_profit)}\n"
        f"R:R: {match.risk_reward:.2f} | Skor: {match.total_score}/100\n"
        f"Onay: {match.confirmation_type} | Confluence: {confluences}\n"
        f"HTF Trend: {_format_trend(ctx.get('htf_trend', 0))} | "
        f"BTC Trend: {_format_trend(ctx.get('btc_trend', 0))}\n"
        f"Kill Zone: {ctx.get('kill_zone_name', 'Yok')}\n\n"
        f"Setup açıklaması: {concept_ctx}\n"
        f"Tetikleme detayı: {match.trigger_reason}\n"
        f"Skor detayı: {breakdown_str}\n\n"
        f"Yukarıdaki bilgilere göre 4 cümle yaz:\n"
        f"1. Ne oldu (hangi price action oluştu, spesifik fiyat seviyesi ver)\n"
        f"2. Neden giriş (setup mantığı, ICT terimleriyle)\n"
        f"3. Plan (TP hedefleri ve beklenti)\n"
        f"4. Dikkat (risk + invalidation: fiyat {match.stop_loss:.6g} seviyesini geçerse plan geçersiz)"
    )

    try:
        return await llm.generate(prompt, system=COMMENTARY_SYSTEM, max_tokens=300)
    except Exception as e:
        logger.error("PA commentary generation failed: %s", e)
        return ""


_DAILY_SUMMARY_SYSTEM = (
    "Sen bir trading asistanısın. Günlük trading özetini kısa ve net Türkçe yaz. "
    "JSON değil, düz metin yaz."
)


async def generate_daily_summary(
    llm: LLMProvider,
    daily_stats: dict,
    trades: list[dict],
) -> str:
    """Generate end-of-day summary."""
    prompt = (
        f"Günlük trading özeti yaz:\n"
        f"İşlem sayısı: {daily_stats.get('trade_count', 0)}\n"
        f"Win rate: %{daily_stats.get('win_rate', 0)}\n"
        f"Toplam PnL: {daily_stats.get('total_pnl', 0)} USDT\n"
        f"Ortalama R:R: {daily_stats.get('avg_rr', 0)}\n"
        f"\nYarın için öneriler ver."
    )

    try:
        return await llm.generate(prompt, system=_DAILY_SUMMARY_SYSTEM, max_tokens=500)
    except Exception as e:
        logger.error("Daily summary generation failed: %s", e)
        return ""


# ── Daily Market Overview ────────────────────────────────────────────────

MARKET_OVERVIEW_SYSTEM = """Sen profesyonel bir kripto piyasa analistisin.
Günlük piyasa özeti hazırla. Türkçe yaz. Kısa ve öz ol. Emoji kullanma.
Önce globalden 1-2 önemli gelişme, sonra kripto piyasa durumu."""

MARKET_OVERVIEW_TEMPLATE = """Aşağıdaki piyasa verisini analiz et ve günlük piyasa özeti hazırla.

== BTC DURUMU ==
Fiyat: ${btc_price:,.1f}
24s Değişim: %{btc_change:+.2f}
24s Hacim: ${btc_volume:,.0f}
24s Yüksek: ${btc_high:,.1f}
24s Düşük: ${btc_low:,.1f}

== EN ÇOK YÜKSELENLER (24s) ==
{top_gainers}

== EN ÇOK DÜŞENLER (24s) ==
{top_losers}

== EN YÜKSEK HACİM (24s) ==
{top_volume}

== GENEL PİYASA ==
Toplam parite sayısı: {total_pairs}
Yükselen: {rising_count} | Düşen: {falling_count}
Ortalama değişim: %{avg_change:+.2f}

== SON HABERLER ==
{news_summary}

---

Kısa özet yaz (maks 150 kelime):
1. Globalden 1-2 önemli gelişme (haberlerden seç)
2. BTC durumu ve kripto piyasa havası
3. Öne çıkan coinler
4. Kısa vadeli beklenti

Düz metin yaz, başlık veya madde işareti kullanma."""


async def generate_market_overview(
    llm: LLMProvider,
    tickers: list[dict],
    news: list[dict] | None = None,
) -> str:
    """Generate daily market overview from ticker data and news.

    Args:
        llm: LLM provider instance
        tickers: List of dicts with keys: symbol, last, high, low, volume, change_pct
        news: Optional list of news items from fetch_all_news()

    Returns:
        Market overview text (Turkish).
    """
    if not tickers:
        return ""

    # Find BTC
    btc = next((t for t in tickers if "BTC" in t.get("symbol", "")), None)
    btc_price = btc["last"] if btc else 0
    btc_change = btc.get("change_pct", 0) if btc else 0
    btc_volume = btc.get("volume_usdt", 0) if btc else 0
    btc_high = btc.get("high", 0) if btc else 0
    btc_low = btc.get("low", 0) if btc else 0

    # Sort for gainers/losers
    sorted_by_change = sorted(tickers, key=lambda t: t.get("change_pct", 0), reverse=True)
    top_gainers = sorted_by_change[:5]
    top_losers = sorted_by_change[-5:]

    # Sort by volume
    sorted_by_vol = sorted(tickers, key=lambda t: t.get("volume_usdt", 0), reverse=True)
    top_volume = sorted_by_vol[:5]

    # Stats
    rising = sum(1 for t in tickers if t.get("change_pct", 0) > 0)
    falling = sum(1 for t in tickers if t.get("change_pct", 0) < 0)
    avg_change = sum(t.get("change_pct", 0) for t in tickers) / max(len(tickers), 1)

    def _fmt_list(items: list[dict], show_vol: bool = False) -> str:
        lines = []
        for t in items:
            sym = t.get("symbol", "?").replace("/USDT", "")
            chg = t.get("change_pct", 0)
            price = t.get("last", 0)
            line = f"  {sym}: ${price:,.2f} (%{chg:+.2f})"
            if show_vol:
                vol = t.get("volume_usdt", 0)
                line += f" | Hacim: ${vol:,.0f}"
            lines.append(line)
        return "\n".join(lines) if lines else "  -"

    # Format news
    from ai.news_fetcher import format_news_for_prompt
    news_summary = format_news_for_prompt(news) if news else "Haber bulunamadi."

    prompt = MARKET_OVERVIEW_TEMPLATE.format(
        btc_price=btc_price,
        btc_change=btc_change,
        btc_volume=btc_volume,
        btc_high=btc_high,
        btc_low=btc_low,
        top_gainers=_fmt_list(top_gainers),
        top_losers=_fmt_list(top_losers),
        top_volume=_fmt_list(top_volume, show_vol=True),
        total_pairs=len(tickers),
        rising_count=rising,
        falling_count=falling,
        avg_change=avg_change,
        news_summary=news_summary,
    )

    try:
        return await llm.generate(prompt, system=MARKET_OVERVIEW_SYSTEM, max_tokens=1000)
    except Exception as e:
        logger.error("Market overview generation failed: %s", e)
        return ""


# --- Helper formatters ---

def _format_trend(trend: int) -> str:
    return {1: "Bullish", -1: "Bearish", 0: "Ranging"}.get(trend, "Unknown")


def _format_sweep(data: dict) -> str:
    if data.get("sweep_occurred"):
        direction = data.get("mtf_sweep_direction", 0)
        sweep_type = "Sellside" if direction == -1 else "Buyside"
        return f"{sweep_type} sweep @ {data.get('mtf_sweep_level', 0):.4f}"
    return "Yok"


def _format_structure(data: dict) -> str:
    parts = []
    if data.get("mtf_bos_after_sweep"):
        parts.append("BOS")
    if data.get("mtf_choch_after_sweep"):
        parts.append("CHoCH")
    return " + ".join(parts) if parts else "Yok"


def _format_fvg(data: dict) -> str:
    count = len(data.get("ltf_active_fvgs", []))
    if count > 0:
        return f"{count} aktif FVG"
    return "Yok"


def _format_ob(data: dict) -> str:
    count = len(data.get("ltf_active_obs", []))
    if count > 0:
        return f"{count} aktif OB"
    return "Yok"
