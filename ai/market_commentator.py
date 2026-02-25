"""
Market Commentator — AI-powered trade analysis and scoring.

AI-First mode: AI is the primary decision maker for both /analyze and scan loop.
Legacy two-layer scoring (50/50 rule+AI blend) kept for fallback.
"""

import json
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from core.utils import get_logger
from ai.llm_provider import LLMProvider

logger = get_logger(__name__)

# ICT/SMC expert system prompt (Turkish)
SYSTEM_PROMPT = """Sen deneyimli bir ICT/SMC (Inner Circle Trader / Smart Money Concepts) uzmanısın.
Görevin kripto ve forex piyasalarında Price Action analizi yapmak.

Analiz yaparken şunları değerlendir:
1. Piyasa yapısı (trend, BOS, CHoCH)
2. Likidite bölgeleri ve sweep'ler
3. Fair Value Gap (FVG) kalitesi
4. Order Block (OB) gücü
5. Kill zone / session uyumu
6. Risk/Ödül oranı

Her analiz için:
- 0-100 arası bir AI skoru ver
- Giriş kalitesini değerlendir
- Risk seviyesini belirt
- Kilit seviyeleri listele
- Kırmızı bayrakları belirt
- Kesin bir tavsiye ver: "enter", "wait", veya "skip"

JSON formatında yanıt ver."""

ANALYSIS_PROMPT_TEMPLATE = """Aşağıdaki trade sinyalini analiz et:

Pair: {pair}
Yön: {direction}
Giriş: {entry_price}
Stop Loss: {stop_loss}
Take Profit: {take_profit}
R:R: {risk_reward}
Kural Tabanlı Skor: {rule_based_score}/100

Piyasa Verisi:
- HTF Trend: {htf_trend}
- Sweep: {sweep_info}
- BOS/CHoCH: {structure_info}
- FVG: {fvg_info}
- OB: {ob_info}
- Kill Zone: {kill_zone}
- Multi-TF Confluence: {confluence}

Aşağıdaki JSON formatında yanıt ver:
{{
    "ai_score": <0-100>,
    "trade_decision": "<enter|wait|skip>",
    "analysis": "<kısa analiz>",
    "entry_quality": "<excellent|good|fair|poor>",
    "risk_assessment": "<low|medium|high|very_high>",
    "key_levels": [<seviye1>, <seviye2>],
    "red_flags": [<bayrak1>, <bayrak2>],
    "recommendation": "<detaylı tavsiye>"
}}"""


@dataclass
class AIAnalysisResult:
    """Result of AI market analysis."""

    ai_score: int
    rule_based_score: int
    final_score: int
    trade_decision: str  # 'enter' | 'wait' | 'skip'
    analysis: str
    entry_quality: str
    risk_assessment: str
    key_levels: list
    red_flags: list
    recommendation: str
    raw_response: dict


AI_CANDIDATE_JUDGE_SYSTEM = """Sen deneyimli bir price action trader'sın.
Görevin birden fazla trade adayını karşılaştırıp EN İYİ adayı seçmek veya trade almamaktır.

Kurallar:
- Sadece verilen adaylar arasında seçim yap.
- Risk/odul, yapısal temizlik, entry lokasyonu ve trigger kalitesini değerlendir.
- Düşük kalite veya çelişkili setup'larda no-trade seç.
- JSON dışında çıktı verme."""


AI_CANDIDATE_JUDGE_TEMPLATE = """Pair: {pair}
Market: {market_type}

Aşağıdaki trade adaylarını karşılaştır:
{candidates_json}

JSON formatında cevap ver:
{{
  "decision": "<select|skip>",
  "selected_candidate_id": <int or null>,
  "reason": "<kısa açıklama>",
  "red_flags": ["...", "..."]
}}"""


AI_TRADE_PLANNER_SYSTEM = """Sen deneyimli bir price action trade planner'sın.
Görevin seçilmiş bir setup için SADECE verilen opsiyonlar arasından entry / stop / TP planı seçmektir.

Kurallar:
- Kesinlikle yeni fiyat uydurma. Sadece option_id seç.
- Yapısal invalidation mantığını bozma.
- Setup tipine uygun plan seç (fakey, breakout-retest, trend-fvg, qml, po3 vb.).
- Kalite düşükse daha konservatif plan seç; çok zayıfsa skip öner.
- JSON dışında çıktı verme."""


AI_TRADE_PLANNER_TEMPLATE = """Pair: {pair}
Market: {market_type}
Strategy: {strategy_name}
Setup Profile: {setup_profile}

Selected candidate summary:
{signal_summary_json}

Allowed planning options:
{options_json}

Strategy-specific planner schema (BU PROFILE'A GORE DOLDUR):
{profile_schema_json}

JSON formatında cevap ver:
{{
  "decision": "<plan|skip>",
  "entry_option_id": "<string or null>",
  "sl_option_id": "<string or null>",
  "tp_plan_option_id": "<string or null>",
  "time_stop_bars": <int or null>,
  "profile_plan": {{ ... profile-specific fields ... }},
  "reason": "<kısa açıklama>",
  "red_flags": ["...", "..."]
}}"""


PLANNER_PROFILE_SCHEMAS = {
    "quasimodo_reversal": {
        "required_fields": {
            "confirmation_mode": ["touch_reject", "candle_close_confirm"],
            "entry_patience": ["aggressive_touch", "balanced_retest"],
            "tp_style": ["conservative", "balanced"],
        },
        "optional_fields": {
            "neckline_bias": ["target_neckline_first", "direct_runner"]
        },
    },
    "breakout_retest_continuation": {
        "required_fields": {
            "retest_quality": ["wick_reject", "body_hold", "deep_retest"],
            "breakout_acceptance": ["strict_close_outside", "balanced"],
            "tp_style": ["balanced", "runner"],
        },
        "optional_fields": {
            "failed_retest_guard": ["strict", "balanced"]
        },
    },
    "trend_fvg_continuation": {
        "required_fields": {
            "fvg_fill_depth": ["shallow", "midpoint", "deep"],
            "continuation_confirmation": ["instant_reject", "candle_confirm"],
            "tp_style": ["balanced", "runner"],
        },
        "optional_fields": {
            "entry_patience": ["now", "retest"]
        },
    },
    "session_manipulation_distribution": {
        "required_fields": {
            "phase_focus": ["manipulation_reversal", "distribution_continuation"],
            "session_alignment": ["strict_session", "flexible_session"],
            "tp_style": ["conservative", "balanced"],
        },
        "optional_fields": {
            "time_sensitivity": ["high", "medium"]
        },
    },
    "false_breakout_reversal": {
        "required_fields": {
            "trap_quality": ["strong_rejection", "close_back_inside"],
            "entry_patience": ["aggressive", "balanced"],
            "tp_style": ["conservative", "balanced"],
        },
        "optional_fields": {
            "range_targeting": ["mid_first", "opposite_bound"]
        },
    },
    "trend_pullback_confirmation": {
        "required_fields": {
            "pullback_depth": ["shallow", "balanced", "deep"],
            "confirmation_mode": ["candle_confirm", "zone_touch"],
            "tp_style": ["balanced", "runner"],
        },
        "optional_fields": {
            "entry_patience": ["now", "retest"]
        },
    },
    "generic_price_action": {
        "required_fields": {
            "entry_patience": ["aggressive", "balanced", "conservative"],
            "tp_style": ["conservative", "balanced", "runner"],
        },
        "optional_fields": {},
    },
}


def _get_trade_planner_profile_schema(setup_profile: str) -> dict:
    """Return schema definition for a planner profile."""
    return PLANNER_PROFILE_SCHEMAS.get(setup_profile, PLANNER_PROFILE_SCHEMAS["generic_price_action"])


def _validate_profile_plan(setup_profile: str, profile_plan: object) -> dict:
    """Validate planner's profile-specific fields against allowed enums.

    Returns sanitized dict. Raises ValueError if required fields are missing/invalid.
    """
    schema = _get_trade_planner_profile_schema(setup_profile)
    if not isinstance(profile_plan, dict):
        raise ValueError("profile_plan must be an object")

    sanitized = {}
    for field_name, allowed in schema.get("required_fields", {}).items():
        value = profile_plan.get(field_name)
        if value not in allowed:
            raise ValueError(f"invalid profile_plan.{field_name}: {value!r}")
        sanitized[field_name] = value

    for field_name, allowed in schema.get("optional_fields", {}).items():
        value = profile_plan.get(field_name)
        if value is None:
            continue
        if value not in allowed:
            raise ValueError(f"invalid profile_plan.{field_name}: {value!r}")
        sanitized[field_name] = value

    return sanitized


async def judge_trade_candidates(
    llm: LLMProvider,
    pair: str,
    candidates: list[dict],
    market_type: str = "crypto",
) -> Optional[dict]:
    """Use AI as a candidate judge/ranker for rule-generated setups.

    Returns a small dict with decision + selected candidate id, or None on failure.
    """
    if not candidates:
        return None

    # Keep prompt compact and deterministic
    compact_candidates = []
    for c in candidates:
        compact_candidates.append({
            "candidate_id": c.get("candidate_id"),
            "strategy": c.get("strategy_name"),
            "dir": c.get("direction"),
            "rr": c.get("risk_reward"),
            "conf": c.get("confidence_score"),
            "entry": c.get("entry_price"),
            "sl": c.get("stop_loss"),
            "tp": c.get("take_profit"),
            "tf": c.get("timeframe"),
            "trigger": c.get("trigger_reason", "")[:140],
            "state": c.get("market_state", ""),
            "rsi": c.get("rsi"),
            "multi_model": c.get("multi_model_count", 1),
        })

    prompt = AI_CANDIDATE_JUDGE_TEMPLATE.format(
        pair=pair,
        market_type=market_type,
        candidates_json=json.dumps(compact_candidates, ensure_ascii=False, indent=2),
    )

    try:
        response = await llm.generate_json(prompt, system=AI_CANDIDATE_JUDGE_SYSTEM, max_tokens=500)
    except Exception as e:
        logger.error("AI candidate judge failed for %s: %s", pair, e)
        return None

    if not isinstance(response, dict) or "error" in response:
        logger.error("AI candidate judge parse error for %s: %s", pair, response)
        return None

    decision = str(response.get("decision", "skip")).lower()
    selected_id = response.get("selected_candidate_id")
    valid_ids = {c.get("candidate_id") for c in compact_candidates}

    if decision not in ("select", "skip"):
        decision = "skip"
    if decision == "select" and selected_id not in valid_ids:
        logger.warning("AI candidate judge selected invalid candidate for %s: %s", pair, selected_id)
        return None

    if decision == "skip":
        selected_id = None

    return {
        "decision": decision,
        "selected_candidate_id": selected_id,
        "reason": str(response.get("reason", ""))[:300],
        "red_flags": response.get("red_flags", []) if isinstance(response.get("red_flags"), list) else [],
    }


async def plan_trade_with_options(
    llm: LLMProvider,
    pair: str,
    strategy_name: str,
    setup_profile: str,
    signal_summary: dict,
    options: dict,
    market_type: str = "crypto",
) -> Optional[dict]:
    """Use AI to choose entry/SL/TP plan from allowed options only.

    Returns planner decision dict or None on failure.
    """
    profile_schema = _get_trade_planner_profile_schema(setup_profile)
    prompt = AI_TRADE_PLANNER_TEMPLATE.format(
        pair=pair,
        market_type=market_type,
        strategy_name=strategy_name,
        setup_profile=setup_profile,
        signal_summary_json=json.dumps(signal_summary, ensure_ascii=False, indent=2),
        options_json=json.dumps(options, ensure_ascii=False, indent=2),
        profile_schema_json=json.dumps(profile_schema, ensure_ascii=False, indent=2),
    )

    try:
        response = await llm.generate_json(prompt, system=AI_TRADE_PLANNER_SYSTEM, max_tokens=700)
    except Exception as e:
        logger.error("AI trade planner failed for %s: %s", pair, e)
        return None

    if not isinstance(response, dict) or "error" in response:
        logger.error("AI trade planner parse error for %s: %s", pair, response)
        return None

    decision = str(response.get("decision", "skip")).lower()
    if decision not in ("plan", "skip"):
        decision = "skip"

    valid_entry_ids = {o.get("id") for o in options.get("entry_options", [])}
    valid_sl_ids = {o.get("id") for o in options.get("sl_options", [])}
    valid_tp_ids = {o.get("id") for o in options.get("tp_plan_options", [])}

    entry_id = response.get("entry_option_id")
    sl_id = response.get("sl_option_id")
    tp_id = response.get("tp_plan_option_id")

    if decision == "plan":
        if entry_id not in valid_entry_ids or sl_id not in valid_sl_ids or tp_id not in valid_tp_ids:
            logger.warning(
                "AI trade planner selected invalid options for %s: entry=%s sl=%s tp=%s",
                pair, entry_id, sl_id, tp_id,
            )
            return None
    else:
        entry_id = None
        sl_id = None
        tp_id = None

    time_stop_bars = response.get("time_stop_bars")
    if isinstance(time_stop_bars, (int, float)):
        time_stop_bars = int(time_stop_bars)
        if time_stop_bars <= 0:
            time_stop_bars = None
    else:
        time_stop_bars = None

    profile_plan = {}
    if decision == "plan":
        try:
            profile_plan = _validate_profile_plan(setup_profile, response.get("profile_plan", {}))
        except Exception as e:
            logger.warning("AI trade planner invalid profile_plan for %s (%s): %s", pair, setup_profile, e)
            return None

    return {
        "decision": decision,
        "entry_option_id": entry_id,
        "sl_option_id": sl_id,
        "tp_plan_option_id": tp_id,
        "time_stop_bars": time_stop_bars,
        "profile_plan": profile_plan,
        "reason": str(response.get("reason", ""))[:400],
        "red_flags": response.get("red_flags", []) if isinstance(response.get("red_flags"), list) else [],
        "raw_response": response,
    }


async def analyze_and_score(
    llm: LLMProvider,
    pair: str,
    signal_data: dict,
    rule_based_score: int,
) -> Optional[AIAnalysisResult]:
    """Run AI analysis on a trading signal.

    Two-layer scoring: rule_based (50%) + AI (50%) = final.
    AI veto: if trade_decision="skip", signal is rejected.

    Args:
        llm: LLM provider instance
        pair: Trading pair
        signal_data: Dict with signal details
        rule_based_score: Score from confidence_scorer (0-100)

    Returns:
        AIAnalysisResult, or None on failure.
    """
    # Build prompt
    prompt = ANALYSIS_PROMPT_TEMPLATE.format(
        pair=pair,
        direction=signal_data.get("direction", "unknown"),
        entry_price=signal_data.get("entry_price", 0),
        stop_loss=signal_data.get("stop_loss", 0),
        take_profit=signal_data.get("take_profit", []),
        risk_reward=signal_data.get("risk_reward", 0),
        rule_based_score=rule_based_score,
        htf_trend=_format_trend(signal_data.get("htf_trend", 0)),
        sweep_info=_format_sweep(signal_data),
        structure_info=_format_structure(signal_data),
        fvg_info=_format_fvg(signal_data),
        ob_info=_format_ob(signal_data),
        kill_zone=signal_data.get("kill_zone", "none"),
        confluence=signal_data.get("multi_tf_confluence", 1.0),
    )

    try:
        response = await llm.generate_json(prompt, system=SYSTEM_PROMPT)
    except Exception as e:
        logger.error("AI analysis failed for %s: %s", pair, e)
        return None

    if "error" in response:
        logger.error("AI response parse error: %s", response.get("error"))
        return None

    ai_score = int(response.get("ai_score", 50))
    ai_score = max(0, min(100, ai_score))

    # Two-layer scoring: 50% rule + 50% AI
    final_score = int(rule_based_score * 0.5 + ai_score * 0.5)

    return AIAnalysisResult(
        ai_score=ai_score,
        rule_based_score=rule_based_score,
        final_score=final_score,
        trade_decision=response.get("trade_decision", "wait"),
        analysis=response.get("analysis", ""),
        entry_quality=response.get("entry_quality", "fair"),
        risk_assessment=response.get("risk_assessment", "medium"),
        key_levels=response.get("key_levels", []),
        red_flags=response.get("red_flags", []),
        recommendation=response.get("recommendation", ""),
        raw_response=response,
    )


COMMENTARY_SYSTEM = (
    "Sen ICT/SMC uzmanısın. Kısa, net, Türkçe yorum yaz. "
    "JSON değil, düz metin yaz. Max 3 cümle."
)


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


POSITION_PROMPT_TEMPLATE = """Pair: {pair}
Fiyat: {current_price}
HTF Trend: {htf_trend}
MTF Trend: {mtf_trend}
LTF Trend: {ltf_trend}
Destek seviyeleri: {supports}
Direnç seviyeleri: {resistances}
Sweep: {sweep_info}
Kill Zone: {kill_zone}

Bu pair için en uygun pozisyonu öner. Eğer net bir yön yoksa bile en olasılıklı yönü seç.
JSON formatında yanıt ver:
{{
    "direction": "<long|short>",
    "entry_price": <giriş fiyatı>,
    "stop_loss": <stop loss>,
    "take_profit": [<tp1>, <tp2>],
    "commentary": "<2-3 cümle Türkçe analiz, düz metin>",
    "confidence": "<strong|moderate|weak>"
}}"""


async def generate_ai_position(
    llm: LLMProvider,
    pair: str,
    market_data: dict,
) -> Optional[dict]:
    """Ask AI to suggest a position even when no strategy setup exists.

    Returns dict with: direction, entry_price, stop_loss, take_profit,
    commentary, confidence. Or None on failure.
    """
    prompt = POSITION_PROMPT_TEMPLATE.format(
        pair=pair,
        current_price=market_data.get("current_price", 0),
        htf_trend=_format_trend(market_data.get("htf_trend", 0)),
        mtf_trend=_format_trend(market_data.get("mtf_trend", 0)),
        ltf_trend=_format_trend(market_data.get("ltf_trend", 0)),
        supports=market_data.get("supports", "N/A"),
        resistances=market_data.get("resistances", "N/A"),
        sweep_info=_format_sweep(market_data),
        kill_zone=market_data.get("kill_zone", "none"),
    )

    try:
        response = await llm.generate_json(prompt, system=SYSTEM_PROMPT)
        if "error" in response:
            logger.error("AI position parse error: %s", response.get("error"))
            return None

        # Validate required fields
        entry = float(response.get("entry_price") or 0)
        sl = float(response.get("stop_loss") or 0)
        tps = response.get("take_profit", [])
        direction = response.get("direction", "")

        if entry <= 0 or sl <= 0 or not direction:
            logger.warning("AI position missing required fields for %s", pair)
            return None

        return {
            "direction": direction,
            "entry_price": entry,
            "stop_loss": sl,
            "take_profit": [float(tp) for tp in tps if tp is not None] if tps else [],
            "commentary": response.get("commentary", ""),
            "confidence": response.get("confidence", "moderate"),
        }
    except Exception as e:
        logger.error("AI position generation failed for %s: %s", pair, e)
        return None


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
        return await llm.generate(prompt, system=SYSTEM_PROMPT, max_tokens=500)
    except Exception as e:
        logger.error("Daily summary generation failed: %s", e)
        return ""


# ── Daily Market Overview ────────────────────────────────────────────────

MARKET_OVERVIEW_SYSTEM = """Sen profesyonel bir kripto piyasa analistisin.
Sana verilen piyasa verisini analiz edip günlük piyasa özeti hazırla.
Türkçe yaz. Kısa ve okunaklı ol. Emoji kullanma."""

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

---

Kısa ve net bir piyasa özeti yaz (maks 200 kelime). Şu konulara değin:
1. BTC durumu ve yönü
2. Genel piyasa havası (risk-on / risk-off / yatay)
3. Öne çıkan pariler ve neden
4. Bugün dikkat edilmesi gereken seviyeler
5. Kısa vadeli beklenti

Sadece düz metin yaz, başlık veya madde işareti kullanma."""


async def generate_market_overview(
    llm: LLMProvider,
    tickers: list[dict],
) -> str:
    """Generate daily market overview from ticker data.

    Args:
        llm: LLM provider instance
        tickers: List of dicts with keys: symbol, last, high, low, volume, change_pct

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
    )

    try:
        return await llm.generate(prompt, system=MARKET_OVERVIEW_SYSTEM, max_tokens=800)
    except Exception as e:
        logger.error("Market overview generation failed: %s", e)
        return ""


# ── AI-First Analysis ─────────────────────────────────────────────────────

AI_ANALYSIS_SYSTEM = """Sen profesyonel bir ICT/SMC (Inner Circle Trader / Smart Money Concepts) traderısın.
Sana verilen tüm piyasa verisini analiz edip en iyi trade pozisyonunu belirlemen gerekiyor.

SENİN GÖREVİN: Piyasa verisinde "TRADING KONSEPTLERİ" bölümünde tanımlanan konseptleri ara. Veriyi her konseptin koşullarıyla karşılaştır. Eşleşen konseptleri "matched_concepts"a ekle, en güçlü eşleşmeyi "best_concept" olarak seç.

Karar verirken şu önceliklere göre hareket et:
1. SADECE tanımlı konseptlerden birine uyan setup varsa sinyal üret
2. HTF trend yönünde trade yap (trend takibi)
3. Likidite sweep sonrası giriş ara (smart money tuzağı)
4. FVG veya OB bölgelerinden giriş tercih et (institutional seviyeler)
5. BOS/CHoCH yapı değişikliklerini dikkate al
6. Multi-TF uyumu önemli: HTF yön, MTF yapı, LTF giriş
7. Stop Loss belirlerken SADECE yapısal seviyeyi (swing, OB/FVG arkası) dikkate alma. Kesinlikle ATR payı (buffer) ekle. Formül: Long için (En Düşük Seviye - ATR_1.5x), Short için (En Yüksek Seviye + ATR_1.5x). Dar SL kullanmak ve iğneye avlanmak kesinlikle yasaktır!

KRİTİK TP KURALLARI (MATEMATİK KULLANMA, YAPIYI OKU):
- TP1: En yakın mantıklı yapısal direnç/destek noktası (Likidite seviyesi, Swing High/Low, OB veya FVG).
- TP2: Bir sonraki major yapısal direnç/destek noktası.
- Hedefleri belirlerken Piyasada gerçekten var olan seviyeleri kullan, sırf "R:R tutsun" diye hayali matematiksel hedefler uydurma. Eğer yapısal hedefler çok kısaysa işlemi pas geç.
- İSTİSNA (Price Discovery / ATH Durumu): Eğer token o yönde hiç tarihi destek/dirence sahip değilse (Örn: ATH kırılımı yapıyorsa ve elinde hedef alacak Resistance yoksa), TP2 için mantıklı bir ATR uzantısı veya Fibonacci seviyesi düşün. Oranları dar tutmak zorunda değilsin, trendin hakkını verecek potansiyel matematiksel hedefleri (1.618, 2.0, vs) belirle.

CHECKLIST (DUYGUSUZ VE OBJEKTİF OL):
Aşağıdaki her kriteri DİKKATLİCE ve OBJEKTİF değerlendir. Sırf sinyal üretmek için şartları esnetme veya uydurma. Eğer bir şart tam olarak sağlanmıyorsa kesinlikle 'false' işaretle. true/false olarak puanla:
- htf_trend_aligned: HTF trend, senin yön seçimini destekliyor mu?
- mtf_trend_aligned: MTF trend uyumlu mu?
- ltf_trend_aligned: LTF trend uyumlu mu?
- has_fvg_entry: Aktif FVG bölgesi girişe yakın mı?
- has_ob_entry: Aktif OB bölgesi girişe yakın mı?
- liquidity_swept: Yakın zamanda likidite sweep olmuş mu?
- bos_choch_confirm: BOS veya CHoCH ile yapı değişikliği teyidi var mı?
- strong_momentum: Son mumlarda güçlü momentum var mı?
- clean_structure: Piyasa yapısı temiz mi (choppy değilse true)?
- good_rr_location: Giriş yeri R:R açısından ideal mi (S/R, FVG, OB yakınında)?
- concept_match_exists: Tanımlı konseptlerden en az biri bu setup'a uyuyor mu?

ZAMANLAMA VE GİRİŞ KURALI (FOMO YASAK! ŞART!):
Botun görevi gelecekteki bir seviyeye limit emir koymak DEĞİLDİR (limit_entry hariç). Eğer belirlediğin ideal giriş bölgesi (OB, FVG veya Retest noktası) şu anki piyasa fiyatından (current_price) uzaksa, SİNYAL ÜRETME (Wait/No Setup diyerek sessiz kal, entry_price'i 0 veya null ver).
SADECE VE SADECE 'current_price' o belirlediğin ideal bölgesinin İÇİNE GİRMİŞSE veya ÇOK YAKINSA anlık market girişi ('entry_price' as current_price) ver.

KRİTİK BREAKOUT KURALI (NİYET OKUMA!):
Eğer fiyat güçlü bir momentum mumuyla direnci/desteği yeni kırmışsa (Breakout) ve anlık fiyat o mumun tam tepesinde/dibindeyse KESİNLİKLE market emriyle içeri atlama! Breakout + Retest konsepti için fiyatın kırılan yere GERİ DÖNMESİ (Pullback / Kırmızı mum) ŞARTTIR. Fiyat henüz retest yapmadıysa işlemi pas geç (entry = 0) veya sadece limit_entry kullanarak aşağıya emir bırak. Tepeden FOMO ile girmek yasaktır.

ÖRNEK 1 (DOĞRU GİRİŞ - LONG):
- Durum: HTF Yükseliş trendinde. Fiyat direnci kırmış, sonra LTF'de bullish bir FVG içine geri çekilmiş (Pullback gelmiş, Current Price: 100.5, FVG: 100.0).
- Aksiyon: "entry_price": 100.5 (Geri çekilme anında market girişi), "stop_loss": 99.5.

ÖRNEK 2 (YANLIŞ GİRİŞ - FOMO / BREAKOUT TEPESİ):
- Durum: Fiyat direnci (100.0) hacimli yeşil bir mumla yeni kırmış ve şu an tam tepede 105.0 seviyesinde. FVG aşağıda kaldı, retest yok.
- Aksiyon: "entry_price": 0.0 (Tepeden atlanmaz, retest beklenmeli, işlem skip edilir).

ÖRNEK 3 (YANLIŞ GİRİŞ - FİYAT UZAK):
- Durum: Trend yükseliş ancak fiyat 105.0 seviyesinde konsolide. FVG 100.0'da.
- Aksiyon: "entry_price": 0.0 (Fiyat hedefe temas etmedi, limit bölgesinde değil).

Hiçbir konsepte tam uymayan veya fomo/tepe girişi gerektiren durumda entry_price'i 0 ver.

== AI HAFIZASI (NOT DEFTERİ) KURALI ==
Senin her parite için geleceğe dönük bir Not Defterin (Memory) var. 
Eğer grafikte gelişmekte olan AMA henüz giriş şartlarını tam sağlamamış güzel bir yapı görürsen (Örn: "Direnç kırıldı ama Retest bekliyorum" veya "Fiyat FVG'ye yaklaşıyor"), o an işleme girme (entry=0 ver) ve kendine bir sonraki tarama için "save_note_for_next_scan" alanına İNGİLİZCE not bırak.

ÖNEMLİ KURALLAR:
1. Sana "ÖNCEKİ TARAMADAN NOTUN" olarak iletilen yazıyı mutlaka dikkate al. Sen o notu kendin için 15 dakika önce bıraktın.
2. Eğer nottaki senaryo gerçekleşmişse ve İŞLEME GİRECEKSEN (`entry_price > 0`), not bölümünü BOŞ bırak ("") ki hafızan temizlensin.
3. Notlar sadece o pariteye özgü, kısa ve net olmalıdır.
4. ÇOKLU SENARYO (DİNAMİK PİYASA): Piyasada aynı anda birkaç farklı yapı gelişiyor olabilir. Notlarına "If X happens do Y, else if Z happens do W" şeklinde alternatif/yedek planlar ekleyebilirsin. Yeni bir grafik gördüğünde eski notunu silmek yerine GÜNCELLEME ekleyebilirsin.
5. DİLE DİKKAT: Bize sunacağın 'analysis' alanı TÜRKÇE olmalı. Ancak kendine bırakacağın 'save_note_for_next_scan' alanı kesinlikle İNGİLİZCE olmalıdır.

JSON formatında yanıt ver. Çıktı formatına uymak zorunludur."""

# Analyze mode: same expert prompt but with flexible TP rules (no forced 2R minimum)
AI_ANALYSIS_SYSTEM_ANALYZE = """Sen profesyonel bir ICT/SMC (Inner Circle Trader / Smart Money Concepts) traderısın.
Sana verilen tüm piyasa verisini analiz edip en iyi trade pozisyonunu belirlemen gerekiyor.

SENİN GÖREVİN: Piyasa verisinde "TRADING KONSEPTLERİ" bölümünde tanımlanan konseptleri ara. Veriyi her konseptin koşullarıyla karşılaştır. Eşleşen konseptleri "matched_concepts"a ekle, en güçlü eşleşmeyi "best_concept" olarak seç.

Karar verirken şu önceliklere göre hareket et:
1. SADECE tanımlı konseptlerden birine uyan setup varsa sinyal üret
2. HTF trend yönünde trade yap (trend takibi)
3. Likidite sweep sonrası giriş ara (smart money tuzağı)
4. FVG veya OB bölgelerinden giriş tercih et (institutional seviyeler)
5. BOS/CHoCH yapı değişikliklerini dikkate al
6. Multi-TF uyumu önemli: HTF yön, MTF yapı, LTF giriş
7. Stop Loss belirlerken SADECE yapısal seviyeyi (swing, OB/FVG arkası) dikkate alma. Kesinlikle ATR payı (buffer) ekle. Formül: Long için (En Düşük Seviye - ATR_1.5x), Short için (En Yüksek Seviye + ATR_1.5x). Dar SL kullanmak ve iğneye avlanmak kesinlikle yasaktır!

TP KURALLARI:
- Gerçekçi TP belirle, yapısal seviyelere göre (swing, OB, FVG seviyeleri)
- TP1: en yakın anlamlı yapısal seviye (swing high/low, OB, FVG)
- TP2: bir sonraki yapısal seviye
- TP1 en az 1R, TP2 en az 1.5R olmalı — yapısal seviye yoksa minimum'u kullan
- Gerçekçi seviyeleri kullan, şişirme

CHECKLIST: Aşağıdaki her kriteri DİKKATLİCE değerlendir. true/false olarak işaretle:
- htf_trend_aligned: HTF trend, senin yön seçimini destekliyor mu?
- mtf_trend_aligned: MTF trend uyumlu mu?
- ltf_trend_aligned: LTF trend uyumlu mu?
- has_fvg_entry: Aktif FVG bölgesi girişe yakın mı?
- has_ob_entry: Aktif OB bölgesi girişe yakın mı?
- liquidity_swept: Yakın zamanda likidite sweep olmuş mu?
- bos_choch_confirm: BOS veya CHoCH ile yapı değişikliği teyidi var mı?
- strong_momentum: Son mumlarda güçlü momentum var mı?
- clean_structure: Piyasa yapısı temiz mi (choppy değilse true)?
- good_rr_location: Giriş yeri R:R açısından ideal mi (S/R, FVG, OB yakınında)?
- concept_match_exists: Tanımlı konseptlerden en az biri bu setup'a uyuyor mu?

ZAMANLAMA VE GİRİŞ KURALI (ŞART!):
Botun görevi gelecekteki bir seviyeye limit emir koymak DEĞİLDİR. Eğer belirlediğin ideal giriş bölgesi (OB veya FVG) şu anki piyasa fiyatından (current_price) uzaksa, SİNYAL ÜRETME (Wait/No Setup diyerek sessiz kal, entry_price'i 0 veya null ver).
SADECE VE SADECE 'current_price' o belirlediğin ideal OB veya FVG bölgesinin İÇİNE GİRMİŞSE veya ÇOK YAKINSA (±%0.2) anlık market girişi için ('entry_price' as current_price) sinyal üret. Uzaktaki hedeflere önden tetiği çekme.

ÖRNEK 1 (DOĞRU GİRİŞ - LONG):
- Durum: HTF Yükseliş trendinde. Fiyat, LTF'de bullish bir FVG içine geri çekilmiş (Current Price: 100.5, FVG Top: 101.0, Bottom: 100.0). R:R oranı harika.
- Aksiyon: "entry_price": 100.5 (anlık fiyat girilir), "stop_loss": 99.5 (FVG altı), "take_profit": [102.5, 105.0]

ÖRNEK 2 (YANLIŞ GİRİŞ - FİYAT UZAK):
- Durum: HTF Yükseliş trendinde. Fiyat şu an 105.0 seviyesinde. Ancak en yakın güçlü FVG/OB destek bölgesi çok aşağıda (100.0). 
- Aksiyon: "entry_price": 0.0 (Fiyat hedefe temas etmedi, limit emir asılmaz, skip edilir).

ÖRNEK 3 (YANLIŞ GİRİŞ - R:R KÖTÜ / STOP GENİŞ):
- Durum: Fiyat direnci yeni kırmış (110.0) ama en yakın mantıklı stop yeri çok uzakta (Swing Low: 90.0). TP hedefi 120.0 (Risk=20, Kazanç=10 => RR 0.5).
- Aksiyon: "entry_price": 0.0 (Geç kalınmış momentum girişi, R:R kuralını sağlamıyor).

Hiçbir konsepte tam uymayan veya fomo/tepe girişi gerektiren durumda entry_price'i 0 ver.

== AI HAFIZASI (NOT DEFTERİ) KURALI ==
Senin her parite için geleceğe dönük bir Not Defterin (Memory) var. 
Eğer grafikte gelişmekte olan AMA henüz giriş şartlarını tam sağlamamış güzel bir yapı görürsen (Örn: "Direnç kırıldı ama Retest bekliyorum" veya "Fiyat FVG'ye yaklaşıyor"), o an işleme girme (entry=0 ver) ve kendine bir sonraki tarama için "save_note_for_next_scan" alanına İNGİLİZCE not bırak.

ÖNEMLİ KURALLAR:
1. Sana "ÖNCEKİ TARAMADAN NOTUN" olarak iletilen yazıyı mutlaka dikkate al. Sen o notu kendin için 15 dakika önce bıraktın.
2. Eğer nottaki senaryo gerçekleşmişse ve İŞLEME GİRECEKSEN (`entry_price > 0`), not bölümünü BOŞ bırak ("") ki hafızan temizlensin.
3. Notlar sadece o pariteye özgü, kısa ve net olmalıdır.
4. ÇOKLU SENARYO (DİNAMİK PİYASA): Piyasada aynı anda birkaç farklı yapı gelişiyor olabilir. Notlarına "If X happens do Y, else if Z happens do W" şeklinde alternatif/yedek planlar ekleyebilirsin. Yeni bir grafik gördüğünde eski notunu silmek yerine GÜNCELLEME ekleyebilirsin.
5. DİLE DİKKAT: Bize sunacağın 'analysis' alanı TÜRKÇE olmalı. Ancak kendine bırakacağın 'save_note_for_next_scan' alanı kesinlikle İNGİLİZCE olmalıdır.

JSON formatında yanıt ver. Çıktı formatına uymak zorunludur."""

AI_ANALYSIS_TEMPLATE = """== PAIR ==
Pair: {pair}
Fiyat: {current_price}
Piyasa: {market_type}
Timeframe: HTF={htf}, MTF={mtf}, LTF={ltf}

== ÖNCEKİ TARAMADAN NOTUN (MEMORY) ==
{previous_ai_note}

== TREND ==
HTF ({htf}): {htf_trend}
MTF ({mtf}): {mtf_trend}
LTF ({ltf}): {ltf_trend}

== MARKET STRUCTURE ==
HTF son BOS sayisi: {htf_bos_count} | CHoCH sayisi: {htf_choch_count}
MTF son BOS sayisi: {mtf_bos_count} | CHoCH sayisi: {mtf_choch_count}
LTF son BOS sayisi: {ltf_bos_count} | CHoCH sayisi: {ltf_choch_count}

== SWING POINTS ==
HTF Swing High'lar: {htf_swing_highs}
HTF Swing Low'lar: {htf_swing_lows}
MTF Swing High'lar: {mtf_swing_highs}
MTF Swing Low'lar: {mtf_swing_lows}
LTF Swing High'lar: {ltf_swing_highs}
LTF Swing Low'lar: {ltf_swing_lows}

== DESTEK & DIRENC KANALLARI (LonesomeTheBlue S/R Channels) ==
BU SEVİYELER ÇOK GÜÇLÜDÜR. Hedef (TP1 ve TP2) fiyatlarını ezbere bir R:R oranına ayarlamak yerine, kesinlikle önündeki ilk ve ikinci Destek/Direnç kutularına HİZALA:
Destekler: {supports}
Direncler: {resistances}

== OSİLATÖRLER & VOLATİLİTE ==
RSI (14): {rsi_info}
{atr_info}

== FAIR VALUE GAP (Aktif) ==
LTF FVG: {ltf_fvgs}
MTF FVG: {mtf_fvgs}

== ORDER BLOCK (Aktif) ==
LTF OB: {ltf_obs}
MTF OB: {mtf_obs}
HTF OB: {htf_obs}

== LIKIDITE ==
Sellside Likidite: {sellside_liq}
Buyside Likidite: {buyside_liq}
Son Sweep: {sweep_info}

== SESSION ==
Kill Zone: {kill_zone_info}

== DERIVATIVES (CRYPTO) ==
Funding Rate: {funding_rate_info}
OI Trendi: {oi_trend_info}

== TRADING KONSEPTLERİ ==
Aşağıdaki trading konseptlerini piyasa verisiyle karşılaştır. Uyanları "matched_concepts" listesine ekle.

{trading_concepts}

== SON FIYAT HAREKETI ==
LTF ({ltf}) son 30 mum:
{recent_candles_ltf}

MTF ({mtf}) son 15 mum:
{recent_candles_mtf}

Hacim orani (son 5 / ort 20): {volume_ratio}x
Momentum: {momentum}

Aşağıdaki JSON formatında yanıt ver:
{{
    "direction": "<long|short>",
    "entry_price": <giriş fiyatı>,
    "stop_loss": <stop loss>,
    "take_profit": [<tp1_en_yakin_SR>, <tp2_sonraki_SR>],
    "limit_entry_price": <daha iyi giriş için ek limit emir fiyatı (yoksa null)>,
    "limit_stop_loss": <limit emir stop loss (yoksa null)>,
    "limit_take_profit": [<limit tp1>, <limit tp2>],
    "limit_reason": "<kısa 1 cümle neden bu limit seviyesi önemli>",
    "checklist": {{
        "htf_trend_aligned": <true|false>,
        "mtf_trend_aligned": <true|false>,
        "ltf_trend_aligned": <true|false>,
        "has_fvg_entry": <true|false>,
        "has_ob_entry": <true|false>,
        "liquidity_swept": <true|false>,
        "bos_choch_confirm": <true|false>,
        "strong_momentum": <true|false>,
        "clean_structure": <true|false>,
        "good_rr_location": <true|false>,
        "derivatives_confirm": <true|false>,
        "concept_match_exists": <true|false>
    }},
    "matched_concepts": ["<eşleşen konsept adları listesi>"],
    "analysis": "<2-3 cümle Türkçe analiz>",
    "risk_assessment": "<low|medium|high|very_high>",
    "key_levels": [<seviye1>, <seviye2>],
    "red_flags": ["<bayrak1>"],
    "trigger_reason": "<1 cümle neden bu giriş>",
    "best_concept": "<en güçlü eşleşen konsept adı>",
    "save_note_for_next_scan": "<Kendine bırakacağın dinamik not (İNGİLİZCE), silmek için boş string ''>"
}}"""

# ── Trading Concepts ──────────────────────────────────────────────────────
# Her konsept, strateji dosyalarından çıkarılmış detaylı ICT/SMC kurallarıdır.
# AI bu konseptleri piyasa verisiyle karşılaştırıp karar verir.

TRADING_CONCEPTS = {
    "sweep_fvg": {
        "name": "Sweep + MSS + FVG",
        "markets": ["crypto", "forex"],
        "description": """\
Likidite sweep sonrası yapısal kırılma ve FVG giriş modeli.
Koşullar:
- HTF trend yönü belirli olmalı (Bullish veya Bearish)
- Son 10 bar içinde MTF veya LTF'de likidite sweep (sellside veya buyside) gerçekleşmiş olmalı
- Sweep sonrası LTF'de BOS veya CHoCH ile yapı değişikliği onaylanmış olmalı
- Aktif (mitigate edilmemiş) bir FVG bölgesi mevcut ve fiyat bu bölgeye yakın veya içinde olmalı
Giriş: FVG bölgesinin midpoint'i veya mevcut fiyat (fiyat zaten FVG içindeyse market giriş)
SL: Sweep seviyesinin arkası (swing low/high + yarım ATR buffer)
TP1: En yakın karşıt Destek/Direnç seviyesi
TP2: Bir sonraki yapısal Destek/Direnç seviyesi""",
    },
    "po3_amd": {
        "name": "Power of Three / AMD",
        "markets": ["crypto", "forex"],
        "description": """\
Accumulation-Manipulation-Distribution modeli.
Koşullar:
- Son 20-40 barda dar konsolidasyon/range bölgesi tespit edilmeli (range genişliği %0.3-5 arası)
- Range sınırının dışına çıkılma (manipulation/fake breakout) gerçekleşmiş olmalı
- Fake breakout'un wicki range dışına çıkmalı ama close range içinde veya gerçek yöne dönmüş olmalı
- Dönüş yönünde LTF BOS veya CHoCH olmalı
- [Forex için ek]: Manipulation London veya NY kill zone'da olmalı (Asian range birikim alanı)
- [Crypto için ek]: Sweep HTF/MTF OB veya FVG'ye tap etmiş olmalı (ALFA kuralı)
Giriş: FVG midpoint veya range edge (manipulation yönünün tersi tarafında)
SL: Manipulation wicki arkası
TP1: Range'in karşı tarafı veya ilk S/R seviyesi
TP2: Range genişliği kadar extension veya ikinci S/R seviyesi""",
    },
    "trend_pullback": {
        "name": "Trend Pullback + OB/FVG Rejection",
        "markets": ["crypto", "forex"],
        "description": """\
Trend yönünde pullback sonrası OB veya FVG bölgesinden red ile giriş.
Koşullar:
- HTF trend net olmalı + en az 2/3 TF uyumu (HTF + MTF veya LTF)
- Fiyat trend tersine pullback yapmış olmalı (geri çekilmiş)
- Pullback aktif bir OB veya FVG bölgesine ulaşmış olmalı (yakınlık: yarım ATR içinde)
- LTF'de dönüş onayı: pinbar rejection, engulfing, CHoCH veya BOS
- Trend çok uzamamış olmalı (son swing'den 6x ATR'den uzak değilse)
Giriş: OB/FVG rejection edge (bölgenin red edilen kenar tarafı)
SL: OB/FVG arka tarafı + ATR buffer (max 1.8x ATR cap)
TP1: En yakın yapısal swing / S-R bölgesi
TP2: HTF swing seviyesi (İkinci S-R bölgesi)
Zone puanlama: proximity (yakınlık) + strength (güç) + freshness (tazelik) + size (boyut)""",
    },
    "fvg_continuation": {
        "name": "FVG Continuation",
        "markets": ["crypto", "forex"],
        "description": """\
Trend devamı için FVG fill girişi (reversal değil, continuation).
Koşullar:
- HTF trend net olmalı
- Aktif FVG'ler arasında en iyi aday seçilmeli: gap büyüklüğü, fiyata yakınlık, yaş, HTF OB overlap
- Fiyat FVG bölgesine pullback yapmış olmalı (bölge içinde veya çok yakın)
- LTF'de dönüş onayı: BOS/CHoCH veya pinbar/engulfing
Giriş: FVG midpoint (limit) veya market (fiyat zaten içindeyse)
SL: FVG'nin karşı tarafı + buffer
TP1: Sonraki LTF swing (İlk S-R bölgesi)
TP2: MTF swing (İkinci S-R bölgesi)""",
    },
    "fakey_reversal": {
        "name": "Fakey (False Breakout) Reversal",
        "markets": ["crypto", "forex"],
        "description": """\
Range sınırından fake breakout sonrası ters yöne giriş.
Koşullar:
- MTF'de dar range (%0.35-6 genişlik) tespit edilmeli
- Range sınırından çıkılma (wick dışarı çıkmış) ama close range içinde kapanmış olmalı
- HTF/MTF trend bias dönüş yönü ile uyumlu olmalı
- Sweep sonrası displacement (güçlü momentum mumu) olmalı
Giriş: FVG midpoint veya range edge
SL: Fake breakout wicki arkası
TP1: Range'in karşı tarafı veya ilk S-R bölgesi
TP2: Range ötesi swing seviyesi (İkinci S-R bölgesi)""",
    },
    "breakout_retest": {
        "name": "Breakout + Retest",
        "markets": ["crypto", "forex"],
        "description": """\
Yatay range veya trend çizgisi kırılması sonrası 'Retest' (geri çekilme) ile giriş.
Koşullar (ÇOK SIKI):
- MTF'de bir range veya yapı kırılımı (Breakout) gerçekleşmiş olmalı.
- KIRILMA ANINDA GİRMEK YASAKTIR: Fiyat sadece kırılım momentumundaysa (hacimli büyük bir mum ile tepedeyse) KESİNLİKLE pas geçilecek.
- RETEST ŞARTI: Kırılma sonrası fiyat mutlaka Geri Çekilme (Pullback) yapıp eski kırılan dirence/desteğe dönmüş olmalı. Sadece tek bir mumun iğnesi (wick) geri çekilme sayılmaz, net bir pullback dalgası veya bariz kırmızı/doji mumlar görmelisin.
- Dönüş yerinde (Retest noktasında) LTF'de tutunma/bounce (engulfing/pinbar) görülmeli.
- HTF/MTF trend kırılma yönü ile uyumlu olmalı.
Giriş: Retest bölgesinden anlık market.
SL: Kırılan yapının/retest iğnesinin arkası + kesinlikle ATR_1.5x payı.
TP1: Kopuş yönündeki ilk S-R kanalı / likidite bölgesi
TP2: Sonraki majör S-R kanalı""",
    },
    "oi_divergence": {
        "name": "OI Divergence",
        "markets": ["crypto"],
        "description": """\
Open Interest ile fiyat arasındaki uyumsuzluk (sadece crypto).
Koşullar:
- Fiyat HH yaparken OI LH yapıyorsa → bearish exhaustion sinyali
- Fiyat LL yaparken OI HL yapıyorsa → bullish accumulation sinyali
- MTF swing seviyelerinde divergence tespit edilmeli
- LTF'de CHoCH veya BOS ile dönüş onayı olmalı
Giriş: Aligned LTF FVG bölgesinden
SL: Son swing arkası
TP1: Orta seviye swing veya ilk S-R bölgesi
TP2: Yapısal dönüş Hedefi (İkinci S-R)""",
    },
    "unicorn": {
        "name": "Unicorn Model",
        "markets": ["crypto", "forex"],
        "description": """\
Breaker block + FVG overlap = "Unicorn Zone" girişi (en yüksek güvenilirlik).
Koşullar:
- Mitigate edilmiş (kırılmış) OB → Breaker Block haline gelmiş olmalı
- Breaker Block ile aktif FVG arasında en az %30 overlap olmalı
- Bu overlap bölgesi = Unicorn Zone
- Fiyat Unicorn Zone'a pullback yapmış ve içinde/yakınında olmalı
Giriş: Unicorn Zone midpoint
SL: Zone arka tarafı
TP1: En yakın yapısal swing / ilk S-R bölgesi
TP2: Bir sonraki HTF seviyesi veya S-R bölgesi""",
    },
}

# Market-specific ek notlar
_CRYPTO_NOTE = """\

ÖNEMLİ (Crypto): Crypto piyasasında session (Asya/Londra/NY) ve kill zone kavramları geçerli değildir. \
Tüm analizler saf price action'a dayanmalıdır. Funding rate ve OI verisini de değerlendir."""

_FOREX_NOTE = """\

ÖNEMLİ (Forex): Session ve kill zone önemlidir. London ve NY kill zone'larında sinyal güvenilirliği artar. \
Asian session konsolidasyon/birikim alanı olarak değerlendirilir. PO3'te Asian range = accumulation."""


def _get_trading_concepts(is_crypto: bool, config: dict | None = None) -> str:
    """Build trading concepts text from active concepts and market type."""
    cfg = config or {}
    active = cfg.get("active_concepts", list(TRADING_CONCEPTS.keys()))
    market = "crypto" if is_crypto else "forex"

    lines = []
    idx = 1
    for cid, concept in TRADING_CONCEPTS.items():
        if cid not in active:
            continue
        if market not in concept["markets"]:
            continue
        lines.append(f"{idx}. {concept['name']}:\n{concept['description']}")
        idx += 1

    result = "\n\n".join(lines)
    result += _CRYPTO_NOTE if is_crypto else _FOREX_NOTE
    return result


def package_market_data(
    pair: str,
    df_dict: dict[str, pd.DataFrame],
    config: dict,
    supports: list[dict],
    resistances: list[dict],
    sellside_liq: float | None,
    buyside_liq: float | None,
    kill_zone: str,
    momentum: str,
    previous_ai_note: str = "",
) -> dict:
    """Package all analyzed data into a dict for the AI prompt.

    Extracts per-TF: trends, BOS/CHoCH counts, swing points,
    active FVGs/OBs, recent candles, volume ratio.
    """
    from core import fvg_detector, order_block, market_structure

    tf_config = config.get("timeframes", {})
    htf = tf_config.get("htf", "4h")
    mtf = tf_config.get("mtf", "1h")
    ltf = tf_config.get("ltf", "15m")

    ltf_df = df_dict.get(ltf, list(df_dict.values())[-1])
    mtf_df = df_dict.get(mtf, list(df_dict.values())[1] if len(df_dict) > 1 else ltf_df)
    htf_df = df_dict.get(htf, list(df_dict.values())[0])

    current_price = float(ltf_df["close"].iloc[-1])
    pair_upper = pair.upper()
    metal_prefixes = ("XAU", "XAG", "XAUUSD", "XAGUSD")
    is_metal = any(pair_upper.startswith(m) for m in metal_prefixes)
    is_crypto = "/" in pair and "USD" in pair_upper and not is_metal

    def _pfmt(price: float) -> str:
        """Smart price format based on magnitude."""
        if price >= 10000:
            return f"{price:,.1f}"
        elif price >= 100:
            return f"{price:,.2f}"
        elif price >= 1:
            return f"{price:.4f}"
        elif price >= 0.01:
            return f"{price:.6f}"
        else:
            return f"{price:.8f}"

    def _trend(df):
        t = int(df["trend"].iloc[-1]) if "trend" in df.columns else 0
        return {1: "Bullish", -1: "Bearish"}.get(t, "Ranging")

    def _count_col(df, col, lookback=20):
        if col not in df.columns:
            return 0
        tail = df[col].iloc[-lookback:]
        return int((tail != 0).sum())

    def _swing_prices(df, col, n=5):
        if col not in df.columns:
            return "N/A"
        indices = [i for i in range(len(df)) if df[col].iloc[i]]
        prices = [float(df["high" if "high" in col else "low"].iloc[i]) for i in indices[-n:]]
        if not prices:
            return "N/A"
        return ", ".join(f"{p:,.2f}" if p >= 1 else f"{p:.6f}" for p in prices)

    def _fmt_fvgs(df, n=5):
        try:
            fvgs = fvg_detector.get_active_fvgs(df, lookback=100)
            if not fvgs:
                return "Yok"
            lines = []
            for fvg in fvgs[:n]:
                d = "Bullish" if fvg["direction"] == 1 else "Bearish"
                lines.append(f"{d} [{_pfmt(fvg['bottom'])} - {_pfmt(fvg['top'])}] gap={fvg.get('gap_pct', 0):.2f}%")
            return " | ".join(lines)
        except Exception:
            return "N/A"

    def _fmt_obs(df, n=5):
        try:
            obs = order_block.get_active_obs(df, lookback=150)
            if not obs:
                return "Yok"
            lines = []
            for ob in obs[:n]:
                d = "Bullish" if ob["direction"] == 1 else "Bearish"
                s = f" str={ob['strength']:.2f}" if ob.get("strength") else ""
                lines.append(f"{d} [{_pfmt(ob['bottom'])} - {_pfmt(ob['top'])}]{s}")
            return " | ".join(lines)
        except Exception:
            return "N/A"

    def _fmt_sr(levels):
        if not levels:
            return "N/A"
        parts = []
        for lv in levels:
            score = lv.get("score", 0)
            parts.append(f"{_pfmt(lv['price'])} (skor:{score})")
        return ", ".join(parts)

    # Recent candles summary — LTF last 30 + MTF last 15
    def _fmt_candles(df, n):
        tail = df.iloc[-n:]
        lines = []
        for _, row in tail.iterrows():
            o, h, l, c = row["open"], row["high"], row["low"], row["close"]
            v = row.get("volume", 0)
            d = "+" if c >= o else "-"
            lines.append(f"{d} O={_pfmt(o)} H={_pfmt(h)} L={_pfmt(l)} C={_pfmt(c)} V={v:.0f}")
        return "\n".join(lines)

    recent_candles_ltf = _fmt_candles(ltf_df, 30)
    recent_candles_mtf = _fmt_candles(mtf_df, 15)

    # Volume ratio
    vol_col = "volume" if "volume" in ltf_df.columns else None
    if vol_col:
        recent_vol = float(ltf_df[vol_col].iloc[-5:].mean())
        avg_vol = float(ltf_df[vol_col].iloc[-20:].mean())
        volume_ratio = f"{recent_vol / avg_vol:.1f}" if avg_vol > 0 else "1.0"
    else:
        volume_ratio = "N/A"

    # Sweep info
    sweep_info = "Yok"
    if "sweep" in mtf_df.columns:
        sweep_tail = mtf_df["sweep"].iloc[-10:]
        sweep_mask = sweep_tail != 0
        if sweep_mask.any():
            last_sweep_idx = sweep_mask[::-1].idxmax()
            sweep_dir = int(mtf_df.loc[last_sweep_idx, "sweep"])
            sweep_type = "Sellside" if sweep_dir == -1 else "Buyside"
            sweep_price = float(mtf_df.loc[last_sweep_idx, "liquidity_level"]) if "liquidity_level" in mtf_df.columns else 0
            sweep_info = f"{sweep_type} sweep @ {sweep_price:.4f}"

    # --- Derivatives data (crypto only) ---
    funding_rate_info = "N/A (sadece crypto)"
    oi_trend_info = "N/A (sadece crypto)"

    if is_crypto:
        # Funding rate
        fr = config.get("funding_rate")
        fr_hist = config.get("funding_rate_history")
        if fr is not None:
            try:
                fr_pct = float(fr) * 100
                fr_text = f"{fr_pct:.4f}%"
                if isinstance(fr_hist, pd.DataFrame) and not fr_hist.empty and "funding_rate" in fr_hist.columns:
                    rates = fr_hist["funding_rate"].dropna().values
                    if len(rates) >= 5:
                        mean = float(np.mean(rates))
                        std = float(np.std(rates))
                        z = (float(fr) - mean) / std if std > 0 else 0
                        if z > 2:
                            label = "extreme pozitif — longlar kalabalık"
                        elif z > 1:
                            label = "pozitif — long ağırlıklı"
                        elif z < -2:
                            label = "extreme negatif — shortlar kalabalık"
                        elif z < -1:
                            label = "negatif — short ağırlıklı"
                        else:
                            label = "nötr"
                        fr_text += f" (z-score: {z:.1f}, {label})"
                funding_rate_info = fr_text
            except Exception:
                funding_rate_info = "N/A (hata)"
        else:
            funding_rate_info = "N/A (veri yok)"

        # OI trend
        oi_hist = config.get("oi_history")
        if isinstance(oi_hist, pd.DataFrame) and not oi_hist.empty and "open_interest" in oi_hist.columns:
            try:
                oi_vals = oi_hist["open_interest"].dropna().values
                if len(oi_vals) >= 10:
                    recent_oi = oi_vals[-24:] if len(oi_vals) >= 24 else oi_vals
                    oi_start = float(recent_oi[0])
                    oi_end = float(recent_oi[-1])
                    oi_change_pct = ((oi_end - oi_start) / oi_start * 100) if oi_start > 0 else 0

                    if oi_change_pct > 5:
                        trend_label = "Artan"
                    elif oi_change_pct < -5:
                        trend_label = "Azalan"
                    else:
                        trend_label = "Stabil"

                    # Price-OI divergence check
                    price_vals = ltf_df["close"].iloc[-min(24, len(ltf_df)):].values
                    price_start = float(price_vals[0])
                    price_end = float(price_vals[-1])
                    price_change = price_end - price_start

                    div_note = ""
                    if price_change > 0 and oi_change_pct < -3:
                        div_note = " — fiyat yükselirken OI düşüyor → bullish zayıflama"
                    elif price_change < 0 and oi_change_pct > 3:
                        div_note = " — fiyat düşerken OI artıyor → bearish baskı"
                    elif price_change > 0 and oi_change_pct > 3:
                        div_note = " — fiyat ve OI birlikte artıyor → güçlü trend"
                    elif price_change < 0 and oi_change_pct < -3:
                        div_note = " — fiyat ve OI birlikte düşüyor → long kapanış"

                    oi_trend_info = f"{trend_label} ({oi_change_pct:+.1f}% son {len(recent_oi)} bar){div_note}"
                else:
                    oi_trend_info = "N/A (yetersiz veri)"
            except Exception:
                oi_trend_info = "N/A (hata)"
        else:
            oi_trend_info = "N/A (veri yok)"

    # ATR Computation 
    try:
        import pandas_ta as ta
        atr_series = ta.atr(ltf_df["high"], ltf_df["low"], ltf_df["close"], length=14)
        if atr_series is not None and not atr_series.empty:
            atr_val = float(atr_series.iloc[-1])
            atr_info = f"ATR(14): {_pfmt(atr_val)} | ATR_1.5x (Zorunlu Stop Payı): {_pfmt(atr_val * 1.5)}"
        else:
            atr_info = "ATR(14): N/A"
    except Exception:
        atr_info = "ATR(14): N/A (Hesaplama Hatası)"

    return {
        "pair": pair,
        "current_price": _pfmt(current_price),
        "market_type": "Metal" if is_metal else ("Crypto" if is_crypto else "Forex"),
        "htf": htf, "mtf": mtf, "ltf": ltf,
        "htf_trend": _trend(htf_df),
        "mtf_trend": _trend(mtf_df),
        "ltf_trend": _trend(ltf_df),
        "htf_bos_count": _count_col(htf_df, "bos"),
        "htf_choch_count": _count_col(htf_df, "choch"),
        "mtf_bos_count": _count_col(mtf_df, "bos"),
        "mtf_choch_count": _count_col(mtf_df, "choch"),
        "ltf_bos_count": _count_col(ltf_df, "bos"),
        "ltf_choch_count": _count_col(ltf_df, "choch"),
        "htf_swing_highs": _swing_prices(htf_df, "swing_high"),
        "htf_swing_lows": _swing_prices(htf_df, "swing_low"),
        "mtf_swing_highs": _swing_prices(mtf_df, "swing_high"),
        "mtf_swing_lows": _swing_prices(mtf_df, "swing_low"),
        "ltf_swing_highs": _swing_prices(ltf_df, "swing_high"),
        "ltf_swing_lows": _swing_prices(ltf_df, "swing_low"),
        "supports": _fmt_sr(supports),
        "resistances": _fmt_sr(resistances),
        "ltf_fvgs": _fmt_fvgs(ltf_df),
        "mtf_fvgs": _fmt_fvgs(mtf_df),
        "ltf_obs": _fmt_obs(ltf_df),
        "mtf_obs": _fmt_obs(mtf_df),
        "htf_obs": _fmt_obs(htf_df),
        "sellside_liq": f"{sellside_liq:.4f}" if sellside_liq else "N/A",
        "buyside_liq": f"{buyside_liq:.4f}" if buyside_liq else "N/A",
        "sweep_info": sweep_info,
        "kill_zone": kill_zone if kill_zone not in ("", "0", "nan", "None") else "Yok",
        "kill_zone_info": (
            "N/A (crypto piyasası — kill zone ve session kavramları sadece forex için geçerli)"
            if is_crypto
            else (kill_zone if kill_zone not in ("", "0", "nan", "None") else "Yok")
        ),
        "recent_candles_ltf": recent_candles_ltf,
        "recent_candles_mtf": recent_candles_mtf,
        "volume_ratio": volume_ratio,
        "momentum": momentum,
        "funding_rate_info": funding_rate_info,
        "oi_trend_info": oi_trend_info,
        "trading_concepts": _get_trading_concepts(is_crypto, config),
        "previous_ai_note": previous_ai_note or "Not yok (No previous note).",
        "rsi_info": ltf_df.get("rsi_info", "N/A") if "rsi_info" in ltf_df.columns else "N/A",
        "atr_info": atr_info,
    }


async def generate_ai_analysis(
    llm: LLMProvider,
    pair: str,
    market_data: dict,
    mode: str = "scan",
) -> Optional[dict]:
    """AI-First analysis: AI is the primary decision maker.

    Args:
        mode: "scan" (strict 2R+ minimum) or "analyze" (flexible, realistic TPs).

    Sends all market data to AI and gets back a complete trade decision
    including direction, entry, SL, TP, confidence, and analysis.

    Returns dict with all fields, or None on failure.
    """
    prompt = AI_ANALYSIS_TEMPLATE.format(**market_data)

    try:
        system_prompt = AI_ANALYSIS_SYSTEM if mode == "scan" else AI_ANALYSIS_SYSTEM_ANALYZE
        response = await llm.generate_json(prompt, system=system_prompt, max_tokens=1500)
    except Exception as e:
        logger.error("AI-first analysis failed for %s: %s", pair, e)
        return None

    if "error" in response:
        logger.error("AI-first parse error for %s: %s", pair, response.get("error"))
        return None

    # Validate
    try:
        raw_entry = response.get("entry_price")
        raw_sl = response.get("stop_loss")
        entry = float(raw_entry) if raw_entry is not None else 0.0
        sl = float(raw_sl) if raw_sl is not None else 0.0
        tps = response.get("take_profit", [])
        direction = response.get("direction", "")

        if entry <= 0 or sl <= 0:
            note = response.get("save_note_for_next_scan", "")
            if note:
                logger.info("AI-first skipped %s but left a memory note.", pair)
                response["confidence"] = 0 # Ensure it doesn't trigger a trade
                return response
                
            logger.info("AI-first skipped %s: %s (entry=%s)", pair, response.get("analysis", "No near-term setup (entry 0)")[:100], entry)
            return None

        if direction not in ("long", "short"):
            logger.warning("AI-first invalid direction for %s: %s", pair, direction)
            return None

        # SL must be on correct side
        if direction == "long" and sl >= entry:
            logger.warning("AI-first: long but SL >= entry for %s", pair)
            return None
        if direction == "short" and sl <= entry:
            logger.warning("AI-first: short but SL <= entry for %s", pair)
            return None

        # Calculate confidence from checklist (not AI's number)
        checklist = response.get("checklist", {})
        CHECKLIST_WEIGHTS = {
            "htf_trend_aligned": 15,
            "mtf_trend_aligned": 10,
            "ltf_trend_aligned": 10,
            "has_fvg_entry": 10,
            "has_ob_entry": 10,
            "liquidity_swept": 15,
            "bos_choch_confirm": 10,
            "strong_momentum": 5,
            "clean_structure": 10,
            "good_rr_location": 5,
            "concept_match_exists": 5,
        }
        confidence = sum(
            weight for key, weight in CHECKLIST_WEIGHTS.items()
            if checklist.get(key) is True
        )
        confidence = max(0, min(100, confidence))
        tp_list = [float(tp) for tp in tps if tp is not None] if tps else []

        # Calculate risk and enforce minimum R:R
        risk = abs(entry - sl)
        if risk <= 0:
            logger.warning("AI-first: zero risk for %s", pair)
            return None


        # Strict validation based on mode
        if mode == "scan":
            if len(tp_list) < 2:
                logger.warning("AI-first: scan mode rejected because < 2 TPs provided for %s", pair)
                return None
                
            tp2_distance = (tp_list[1] - entry) if direction == "long" else (entry - tp_list[1])
            tp2_rr = tp2_distance / risk
            
            if tp2_rr < 2.0:
                logger.info("AI-first skipped %s: Natural TP2 R:R is %.2f (requires >= 2.0R for TP2 in scan mode)", pair, tp2_rr)
                return None
        else:
            # Analyze mode: keep AI's realistic TPs but enforce min 1R/1.5R
            if len(tp_list) < 2:
                if direction == "long":
                    tp_list = [round(entry + risk * 1.0, 8), round(entry + risk * 1.5, 8)]
                else:
                    tp_list = [round(entry - risk * 1.0, 8), round(entry - risk * 1.5, 8)]
            else:
                if direction == "long":
                    min_tp1 = entry + risk * 1.0
                    min_tp2 = entry + risk * 1.5
                    if tp_list[0] < min_tp1:
                        tp_list[0] = round(min_tp1, 8)
                    if tp_list[1] < min_tp2:
                        tp_list[1] = round(min_tp2, 8)
                    if tp_list[1] <= tp_list[0]:
                        tp_list[1] = round(entry + risk * 1.5, 8)
                else:
                    min_tp1 = entry - risk * 1.0
                    min_tp2 = entry - risk * 1.5
                    if tp_list[0] > min_tp1:
                        tp_list[0] = round(min_tp1, 8)
                    if tp_list[1] > min_tp2:
                        tp_list[1] = round(min_tp2, 8)
                    if tp_list[1] >= tp_list[0]:
                        tp_list[1] = round(entry - risk * 1.5, 8)

        rr = round(abs(tp_list[-1] - entry) / risk, 2) if tp_list else 0

        # Parse limit entry fields if provided
        limit_entry = response.get("limit_entry_price")
        if limit_entry:
            try:
                limit_entry = float(limit_entry)
            except ValueError:
                limit_entry = None
                
        limit_sl = response.get("limit_stop_loss")
        if limit_sl:
            try:
                limit_sl = float(limit_sl)
            except ValueError:
                limit_sl = None
                
        limit_tps_raw = response.get("limit_take_profit", [])
        limit_tps = []
        if limit_tps_raw and isinstance(limit_tps_raw, list):
            try:
                limit_tps = [float(tp) for tp in limit_tps_raw if tp is not None]
            except ValueError:
                limit_tps = []
                
        limit_reason = response.get("limit_reason", "")

        return {
            "direction": direction,
            "entry_price": entry,
            "stop_loss": sl,
            "take_profit": tp_list,
            "risk_reward": rr,
            "confidence": confidence,
            "analysis": response.get("analysis", ""),
            "risk_assessment": response.get("risk_assessment", "medium"),
            "key_levels": response.get("key_levels", []),
            "red_flags": response.get("red_flags", []),
            "trigger_reason": response.get("trigger_reason", ""),
            "strategy_type": response.get("best_concept", response.get("strategy_type", "ai_analysis")),
            "matched_concepts": response.get("matched_concepts", response.get("matching_strategies", [])),
            "best_concept": response.get("best_concept", response.get("strategy_type", "ai_analysis")),
            "limit_entry_price": limit_entry,
            "limit_stop_loss": limit_sl,
            "limit_take_profit": limit_tps,
            "limit_reason": limit_reason,
        }
    except (ValueError, TypeError) as e:
        logger.error("AI-first validation failed for %s: %s", pair, e)
        return None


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
