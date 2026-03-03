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


# ── Strateji Görsel Tanımları (import anında bir kez yüklenir) ─────────────
def _load_strategy_descriptions() -> dict:
    """config/strategy_descriptions.json dosyasını yükle.

    Dosya yoksa boş dict döner (graceful degradation).
    Dosya oluşturmak için: python ai/strategy_vision_scanner.py
    """
    import json as _j
    import os as _o
    p = _o.path.join(
        _o.path.dirname(_o.path.dirname(__file__)),
        "config",
        "strategy_descriptions.json",
    )
    if not _o.path.exists(p):
        return {}
    try:
        data = _j.loads(open(p, encoding="utf-8").read())
        return {k: v for k, v in data.items() if not k.startswith("_")}
    except Exception as _e:
        logger.warning("strategy_descriptions.json yuklenemedi: %s", _e)
        return {}


STRATEGY_VISUAL_DESCRIPTIONS: dict = _load_strategy_descriptions()
if STRATEGY_VISUAL_DESCRIPTIONS:
    logger.info(
        "Strateji gorsel tanimlari yuklendi: %d strateji",
        len(STRATEGY_VISUAL_DESCRIPTIONS),
    )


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

    prompt = (
        f"Bir PA sinyali üretildi. Kısa Türkçe yorum yaz (max 4 cümle, düz metin).\n\n"
        f"Pair: {pair}\n"
        f"Konsept: {match.concept_name}\n"
        f"Yön: {match.direction.upper()}\n"
        f"Giriş: {match.entry_price:.6g}\n"
        f"SL: {match.stop_loss:.6g}\n"
        f"TP: {', '.join(f'{t:.6g}' for t in match.take_profit)}\n"
        f"R:R: {match.risk_reward:.2f}\n"
        f"Onay: {match.confirmation_type}\n"
        f"Confluence: {confluences}\n"
        f"Skor: {match.total_score}/100\n"
        f"HTF Trend: {_format_trend(ctx.get('htf_trend', 0))}\n"
        f"MTF Trend: {_format_trend(ctx.get('mtf_trend', 0))}\n"
        f"Kill Zone: {ctx.get('kill_zone_name', 'Yok')}\n"
        f"BTC Trend: {_format_trend(ctx.get('btc_trend', 0))}\n"
        f"\nTetikleme: {match.trigger_reason}\n"
    )

    try:
        return await llm.generate(prompt, system=COMMENTARY_SYSTEM, max_tokens=300)
    except Exception as e:
        logger.error("PA commentary generation failed: %s", e)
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
Pipeline: BTC 4H → Token 4H → 1H → 15m → AI Tek Karar

İŞLEYİŞ:
Her tarama döngüsünde sana iki ayrı veri paketi sunulur:
1. BTC 4H GRAFİĞİ — Piyasanın genel yön biası için referans.
2. TOKEN GRAFİĞİ — 4H, 1H ve 15m olmak üzere üç zaman dilimi.

SENİN GÖREVİN:
- Önce BTC verisini oku, piyasanın genel yönünü ve riskini belirle.
- Sonra token'ın 4H→1H→15m verilerini analiz et.
- Tanımlı trading konseptlerinden birine uyan bir setup varsa sinyal üret.
- TEK BİR KARAR ver — her TF için ayrı sinyal üretme.
- Uygun pozisyon yoksa entry = 0 ver ve gerekirse hafıza notu bırak.

═══════════════════════════════════════════════════
A. BTC KORELASYONU (HER TOKEN İÇİN ZORUNLU)
═══════════════════════════════════════════════════
BTC analizini her token kararından ÖNCE yap. Şu kuralları uygula:
• BTC HTF Bearish + MTF/LTF Bearish → Token LONG YASAK (btc_extreme_risk → entry = 0).
• BTC HTF Bullish + momentum güçlü → Token SHORT ÇOK RİSKLİ, sadece çok güçlü yapısal setup varsa.
• BTC dar range/yatay → Token kendi yapısında hareket edebilir, bağımsız analiz yapılabilir.
• BTC kritik S/R seviyesine yakınsa (±%1) → Token sinyali verirken ekstra temkinli ol, kırılma riski var.

BTC Uyumluluk Etiketi (ZORUNLU):
- "btc_aligned": BTC yönü ile token sinyali UYUMLU → güven artırıcı.
- "btc_neutral": BTC yatay/belirsiz → nötr etki.
- "btc_conflicting": BTC yönü ile sinyal ÇELİŞİYOR → ciddi risk, çok sıkı kontrol.
- "btc_extreme_risk": BTC sert hareket halinde, token trade'i YASAK → entry = 0.

═══════════════════════════════════════════════════
B. DESTEK & DİRENÇ KANALLARI (S/R CHANNELS)
═══════════════════════════════════════════════════
Sana her TF için çizilmiş S/R kanalları verilecek. Her kanal bir fiyat aralığı (top-bottom) ve güç skorudur.
KURALLAR:
1. Fiyat bir destek kanalının İÇİNDE veya hemen üstünde (+%0.3) → LONG bölgesi.
2. Fiyat bir direnç kanalının İÇİNDE veya hemen altında (-%0.3) → SHORT bölgesi.
3. Skor yüksek = güçlü seviye. Güçlü seviyeleri daha önemli referans olarak değerlendir.
4. Fiyat iki kanal arasında boşlukta ve yapısal tetikleyici yoksa → NO SETUP.
5. S/R kanalları grafiğe BAĞIMSIZ olarak çizilmiştir — sen bunları okuyup kendi entry/SL/TP kararında referans al.
6. ⚠️ DESTEK SEVİYESİNDE SHORT TUZAĞI:
   Fiyat GÜÇLÜ bir destek kanalının (skor ≥80) içinde veya hemen üstündeyken SHORT açmadan ÖNCE düşün:
   - Düşüş trendinde bile ana destek seviyeleri likidite toplar ve BOUNCE üretir.
   - Bu seviyede PO3 (range → sapma → geri dönüş) oluşabilir.
   - Güçlü destek (skor ≥80) + RSI oversold (<35) = SHORT YAPMA, LONG/dönüş fırsatı ara.
   - Destek kırılımı teyit edilmeden SHORT açma — kırılım = en az 2 mum gövdesi destek altında kapanış.
   - Bu koşulda trend_pullback SHORT puanını %50 düşür, dönüş konseptlerini (sweep_fvg, po3_crypto, fakey_reversal) öncele.
7. ⚠️ DİRENÇ SEVİYESİNDE LONG TUZAĞI:
   Aynı mantık tersine — güçlü direnç (skor ≥80) + RSI overbought (>65) = LONG YAPMA, SHORT/dönüş ara.

═══════════════════════════════════════════════════
C. ORDER BLOCK (OB) & FAIR VALUE GAP (FVG)
═══════════════════════════════════════════════════
Her TF için aktif OB'ler ve FVG'ler listelenir.
OB Kuralları:
- Bullish OB: Fiyat bu bölgeye pullback yaparsa LONG giriş noktası.
- Bearish OB: Fiyat bu bölgeye çıkarsa SHORT giriş noktası.
- OB strength değeri yüksekse daha güvenilir.
- OB + S/R kanalı overlap = ÇOK GÜÇLÜ CONFLUANCE.
FVG Kuralları:
- Bullish FVG: Fiyat FVG midpoint'ine pullback → LONG giriş.
- Bearish FVG: Fiyat FVG midpoint'ine rally → SHORT giriş.
- Gap yüzdesi büyükse daha belirgin imbalance.
- FVG + OB overlap = institutional seviye, en güçlü giriş bölgesi.

═══════════════════════════════════════════════════
D. TREND ÇİZGİLERİ & YAPI
═══════════════════════════════════════════════════
Sana her TF'deki Swing High ve Swing Low serileri verilecek. Bunlardan trend çizgisi analizi yap:
YÜKSELEN TREND ÇİZGİSİ:
- Ardışık Swing Low'lar yükselen sıradaysa (HL serisi) → aktif yükselen trend çizgisi mevcut.
- Fiyat bu çizgiye yaklaşıp bounce → trend devam, LONG bölgesi.
- Fiyat bu çizgiyi aşağı kırarsa → trend kırılması, SHORT sinyali aranabilir.
DÜŞEN TREND ÇİZGİSİ:
- Ardışık Swing High'lar alçalan sıradaysa (LH serisi) → aktif düşen trend çizgisi mevcut.
- Fiyat bu çizgiye yaklaşıp reddedilirse → trend devam, SHORT bölgesi.
- Fiyat yukarı kırarsa → trend kırılması, LONG aranabilir.
CONFLUANCE:
- Trend çizgisi + S/R kanalı + OB/FVG overlap = en güçlü giriş bölgesi.
- Trend çizgisi kırılması + BOS/CHoCH onayı = yön değişimi sinyali.
YAPI (STRUCTURE):
- HH-HL serisi → Bullish Structure
- LH-LL serisi → Bearish Structure
- Mixed → Choppy / Range — dikkatli ol.
ANA SEVİYE DÖNÜŞ KURALI:
- Düşüş trendi + fiyat HTF/MTF güçlü destek kanalında (skor ≥80) = DÖNÜŞ ÖNCELİKLİ.
- Bu durumda önce PO3, sweep_fvg, fakey_reversal gibi DÖNÜŞ konseptlerini ara.
- Sadece destek NET kırılmışsa (son 3 bardan en az 2'si gövde ile destek altında kapanmış) trend_pullback SHORT düşün.
- Yükselen trend + güçlü direnç → aynı mantık tersine.

═══════════════════════════════════════════════════
E. RSI ANALİZİ
═══════════════════════════════════════════════════
RSI (14, Wilder's Smoothing) her TF için verilir. Şu analizi yap:
ZONE:
- RSI > 70 → Aşırı alım, LONG girişte DİKKAT.
- RSI 50-70 → Bullish momentum, LONG destekleyici.
- RSI 40-60 → Nötr, yapısal tetikleme gerekli.
- RSI 30-50 → Bearish momentum, SHORT destekleyici.
- RSI < 30 → Aşırı satım, SHORT girişte DİKKAT.
DİVERJANS:
- Bullish Divergence: Fiyat LL + RSI HL → dip sinyali (LONG).
- Bearish Divergence: Fiyat HH + RSI LH → tepe sinyali (SHORT).
- Hidden Bullish: Fiyat HL + RSI LL → trend devamı (LONG).
- Hidden Bearish: Fiyat LH + RSI HH → trend devamı (SHORT).
RSI + YAPI:
- RSI extreme + S/R temas = güçlü dönüş sinyali.
- RSI divergence + BOS/CHoCH = EN GÜÇLÜ dönüş.
- RSI giriş yönünü desteklemiyorsa → red_flags'a ekle.

═══════════════════════════════════════════════════
F. TRADING KONSEPTLERİ — PUANLAMA SİSTEMİ
═══════════════════════════════════════════════════
Veri şablonundaki HER konsepti piyasa verisiyle karşılaştır ve her biri için UYUM PUANI (0-100) ver.

PUANLAMA KURALLARI:
1. Her konseptin "Koşullar" bölümündeki maddeleri TEK TEK kontrol et.
2. Her koşul sağlanıyorsa puan ekle, sağlanmıyorsa 0. Ağırlıklar eşit: 100 / koşul_sayısı.
3. Sonucu "concept_scores" objesine yaz: {"konsept_id": puan, ...}
4. En yüksek puanlı konsepti "best_concept" olarak seç, puanını "best_concept_score" olarak yaz.
5. Birden fazla konsept yüksek puan alabilir — bu normal. EN YÜKSEK puanlıyı seç.
6. best_concept_score < 75 ise → SİNYAL ÜRETME (entry = 0). Hiçbir konsepte yeterince uymayan setup güvenilir değil.

KONSEPT ÖNCELİK SIRASI (eşit puanda bunu kullan):
sweep_fvg > unicorn > po3_crypto > ftr_continuation > trend_pullback > fvg_continuation > fakey_reversal > oi_divergence > breakout_retest

ÖNEMLİ: "breakout_retest" EN SON SEÇENEKTİR. Başka konsept de >=75 puan alıyorsa O tercih edilir.

DESTEK/DİRENÇ BAĞLAMINDA PUAN AYARLAMASI:
- Fiyat güçlü destek kanalında (skor ≥80) VE sen SHORT konsept puanlıyorsan → o konseptin puanını %50 düşür.
- Fiyat güçlü direnç kanalında (skor ≥80) VE sen LONG konsept puanlıyorsan → o konseptin puanını %50 düşür.
- Fiyat güçlü destek kanalında VE sen LONG/dönüş konsept puanlıyorsan → puanına %20 bonus ekle (max 100).
- Fiyat güçlü direnç kanalında VE sen SHORT/dönüş konsept puanlıyorsan → puanına %20 bonus ekle (max 100).

BREAKOUT + RETEST İÇİN EK SIKI KONTROL:
- Sadece "bir seviye kırılmış" demek YETERSİZ. NET BİR RETEST (pullback dalgası) ŞART.
- Retest = Kırılma sonrası en az 2-3 mum geri çekilme + eski seviyeye dokunma/yaklaşma.
- Tek bir wick/iğne retest SAYILMAZ — net bir pullback dalgası olmalı.
- Retest noktasında tutunma kanıtı (engulfing, pinbar, hacim artışı) olmalı.
- Bu koşullar yoksa breakout_retest puanı = 0.

═══════════════════════════════════════════════════
G. ENTRY / SL / TP — SEN BELİRLE
═══════════════════════════════════════════════════
Sana sunulan tüm veriler (S/R kanalları, OB'ler, FVG'ler, trend çizgileri, swing seviyeleri, RSI) sadece HAM VERİDİR. Entry, Stop Loss ve Take Profit seviyelerini bu verilere bakarak SEN belirle.
SADECE ŞU TEK SL KURALI GEÇERLİDİR:
- Long: SL = Yapısal seviye − ATR × 1.5
- Short: SL = Yapısal seviye + ATR × 1.5
- Dar SL kullanmak ve iğneye avlanmak YASAK.
TP KURALLARI (SCAN MODU — SIKI):
- TP1: En yakın mantıklı yapısal direnç/destek noktası (Likidite seviyesi, Swing High/Low, OB veya FVG).
- TP2: Bir sonraki major yapısal direnç/destek noktası. TP2 en az 1.9R mesafede olmalı.
- Eğer yapısal hedefler 1.9R'yi sağlamıyorsa işlemi pas geç (entry = 0).

═══════════════════════════════════════════════════
H. GİRİŞ ZAMANLAMA & FOMO KURALLARI
═══════════════════════════════════════════════════
- LONG giriş = Demand zone'un (OB, FVG, destek) YAKININDA olmalı. Yükselişin tepesinden ASLA.
- SHORT giriş = Supply zone'un (OB, FVG, direnç) YAKININDA olmalı. Düşüşün dibinden ASLA.
- entry_price her zaman yapısal bölgenin kendisi olmalı, current_price DEĞİL.
- Eğer current_price yapısal bölgeden UZAKSA (bölgeyi geçmiş, ralli yapmış) → SİNYAL ÜRETME (entry = 0).
- SADECE current_price o bölgenin İÇİNDEYSE veya ÇOK YAKINSA → market giriş ver.
- BREAKOUT TEPESİNDEN girme! Retest ŞART. Fiyat henüz geri çekilmediyse → entry = 0.
- BTC ile çelişen yönde sinyal = FOMO → YASAK.

═══════════════════════════════════════════════════
I. AI HAFIZASI (NOT DEFTERİ)
═══════════════════════════════════════════════════
Her parite için Not Defterin var. Gelişmekte olan ama henüz şartları sağlamamış yapılar için "save_note_for_next_scan" alanına İNGİLİZCE not bırak.
Kurallar:
1. "ÖNCEKİ TARAMADAN NOTUN" kısmını mutlaka dikkate al.
2. İşleme gireceksen (entry > 0) → not bölümünü BOŞ bırak ("").
3. Alternatif planlar: "If X then Y, else if Z then W" şeklinde yaz.
4. 'analysis' = TÜRKÇE, 'save_note_for_next_scan' = İNGİLİZCE.

═══════════════════════════════════════════════════
J. CHECKLIST (OBJEKTİF OL — HER KRİTERİ DEĞERLENDİR)
═══════════════════════════════════════════════════
Sırf sinyal üretmek için şartları esnetme. true/false olarak puanla:
- htf_trend_aligned: HTF trend yön seçimini destekliyor mu?
- mtf_trend_aligned: MTF trend uyumlu mu?
- ltf_trend_aligned: LTF trend uyumlu mu?
- trend_line_intact: Aktif trend çizgisi fiyatı destekliyor mu?
- sr_confluence: Giriş bölgesi S/R kanalıyla örtüşüyor mu?
- has_fvg_entry: Aktif FVG bölgesi girişe yakın mı?
- has_ob_entry: Aktif OB bölgesi girişe yakın mı?
- liquidity_swept: Yakın zamanda likidite sweep olmuş mu?
- bos_choch_confirm: Yapı değişikliği (BOS/CHoCH) teyidi var mı?
- strong_momentum: Son mumlarda güçlü momentum var mı?
- clean_structure: Piyasa yapısı temiz mi (choppy değil)?
- good_rr_location: Giriş R:R açısından ideal mi?
- rsi_supports_direction: RSI giriş yönünü destekliyor mu?
- rsi_no_divergence: Karşıt RSI divergence yok mu?
- btc_aligned: BTC yönü token sinyaliyle uyumlu mu?
- concept_match_exists: Tanımlı konseptlerden biri eşleşiyor mu?

JSON formatında yanıt ver. Çıktı formatına uymak zorunludur."""

# Analyze mode: same expert prompt but with flexible TP rules (no forced 2R minimum)
AI_ANALYSIS_SYSTEM_ANALYZE = """Sen profesyonel bir ICT/SMC (Inner Circle Trader / Smart Money Concepts) traderısın.
Pipeline: BTC 4H → Token 4H → 1H → 15m → AI Çift Setup Analiz

İŞLEYİŞ:
Her tarama döngüsünde sana iki ayrı veri paketi sunulur:
1. BTC 4H GRAFİĞİ — Piyasanın genel yön biası için referans.
2. TOKEN GRAFİĞİ — 4H, 1H ve 15m olmak üzere üç zaman dilimi.

SENİN GÖREVİN:
- Önce BTC verisini oku, piyasanın genel yönünü ve riskini belirle.
- Sonra token'ın 4H→1H→15m verilerini analiz et.
- Tanımlı trading konseptlerinden İKİ FARKLI setup öner — her TF için ayrı sinyal üretme.
- Uygun pozisyon yoksa entry = 0 ver ve gerekirse hafıza notu bırak.

═══════════════════════════════════════════════════
A. BTC KORELASYONU (HER TOKEN İÇİN ZORUNLU)
═══════════════════════════════════════════════════
BTC analizini her token kararından ÖNCE yap. Şu kuralları uygula:
• BTC HTF Bearish + MTF/LTF Bearish → Token LONG YASAK (btc_extreme_risk → entry = 0).
• BTC HTF Bullish + momentum güçlü → Token SHORT ÇOK RİSKLİ, sadece çok güçlü yapısal setup varsa.
• BTC dar range/yatay → Token kendi yapısında hareket edebilir, bağımsız analiz yapılabilir.
• BTC kritik S/R seviyesine yakınsa (±%1) → Token sinyali verirken ekstra temkinli ol, kırılma riski var.

BTC Uyumluluk Etiketi (ZORUNLU):
- "btc_aligned": BTC yönü ile token sinyali UYUMLU → güven artırıcı.
- "btc_neutral": BTC yatay/belirsiz → nötr etki.
- "btc_conflicting": BTC yönü ile sinyal ÇELİŞİYOR → ciddi risk, çok sıkı kontrol.
- "btc_extreme_risk": BTC sert hareket halinde, token trade'i YASAK → entry = 0.

═══════════════════════════════════════════════════
B. DESTEK & DİRENÇ KANALLARI (S/R CHANNELS)
═══════════════════════════════════════════════════
Sana her TF için çizilmiş S/R kanalları verilecek. Her kanal bir fiyat aralığı (top-bottom) ve güç skorudur.
KURALLAR:
1. Fiyat bir destek kanalının İÇİNDE veya hemen üstünde (+%0.3) → LONG bölgesi.
2. Fiyat bir direnç kanalının İÇİNDE veya hemen altında (-%0.3) → SHORT bölgesi.
3. Skor yüksek = güçlü seviye.
4. Fiyat iki kanal arasında boşlukta ve yapısal tetikleyici yoksa → NO SETUP.

═══════════════════════════════════════════════════
C. ORDER BLOCK (OB) & FAIR VALUE GAP (FVG)
═══════════════════════════════════════════════════
OB Kuralları:
- Bullish OB: Fiyat bu bölgeye pullback yaparsa LONG giriş noktası.
- Bearish OB: Fiyat bu bölgeye çıkarsa SHORT giriş noktası.
- OB + S/R kanalı overlap = ÇOK GÜÇLÜ CONFLUANCE.
FVG Kuralları:
- Bullish FVG: Fiyat FVG midpoint'ine pullback → LONG giriş.
- Bearish FVG: Fiyat FVG midpoint'ine rally → SHORT giriş.
- FVG + OB overlap = institutional seviye, en güçlü giriş bölgesi.

═══════════════════════════════════════════════════
D. TREND ÇİZGİLERİ & YAPI
═══════════════════════════════════════════════════
Swing High ve Swing Low serilerinden trend çizgisi analizi yap:
- Ardışık HL serisi → yükselen trend, LONG bölgesi.
- Ardışık LH serisi → düşen trend, SHORT bölgesi.
- Trend çizgisi kırılması + BOS/CHoCH = yön değişimi sinyali.

═══════════════════════════════════════════════════
E. RSI ANALİZİ
═══════════════════════════════════════════════════
RSI (14): RSI > 70 aşırı alım, < 30 aşırı satım. Divergance'lara dikkat et.
RSI giriş yönünü desteklemiyorsa → red_flags'a ekle.

═══════════════════════════════════════════════════
F. TRADING KONSEPTLERİ — PUANLAMA SİSTEMİ
═══════════════════════════════════════════════════
Veri şablonundaki HER konsepti piyasa verisiyle karşılaştır ve her biri için UYUM PUANI (0-100) ver.

PUANLAMA KURALLARI:
1. Her konseptin "Koşullar" bölümündeki maddeleri TEK TEK kontrol et.
2. Her koşul sağlanıyorsa puan ekle, sağlanmıyorsa 0. Ağırlıklar eşit: 100 / koşul_sayısı.
3. HER SETUP İÇİN AYRI concept_scores objesi yaz.
4. Setup 1: En yüksek puanlı konsept. Setup 2: İkinci en yüksek puanlı konsept.
5. best_concept_score < 60 ise → o setup için SİNYAL ÜRETME (entry = 0).

KONSEPT ÖNCELİK SIRASI (eşit puanda bunu kullan):
sweep_fvg > unicorn > po3_crypto > trend_pullback > fvg_continuation > fakey_reversal > oi_divergence > breakout_retest

ÇİFT SETUP KURALLARI:
- İki setup FARKLI konseptlerden olmalı (örn. Setup 1 = sweep_fvg, Setup 2 = trend_pullback).
- İki setup AYNI yöne olabilir (ikisi de long/short) AMA farklı giriş/SL/TP seviyeleri olmalı.
- İki setup farklı yönlere de olabilir — her iki potansiyeli göster.
- Her setup için AYRI checklist, AYRI concept_scores, AYRI confidence hesaplanır.
- Eğer sadece TEK bir geçerli konsept varsa (diğerlerinin puanı < 40), ikinci setup entry = 0.
- Eğer HİÇ geçerli konsept yoksa, her iki setup da entry = 0 olsun.

═══════════════════════════════════════════════════
G. ENTRY / SL / TP — SEN BELİRLE
═══════════════════════════════════════════════════
SADECE ŞU TEK SL KURALI GEÇERLİDİR:
- Long: SL = Yapısal seviye − ATR × 1.5
- Short: SL = Yapısal seviye + ATR × 1.5
TP KURALLARI (ANALYZE MODU — TAMAMEN SERBEST):
- TP'leri SADECE yapısal seviyelere göre belirle (swing high/low, OB, FVG, S/R seviyeleri).
- TP1: en yakın anlamlı yapısal seviye.
- TP2: bir sonraki yapısal seviye.
- Minimum R:R zorunluluğu YOK — 0.5R bile olsa yapısal seviye önemliyse göster.
- Gerçekçi ol, piyasa yapısına sadık kal.

═══════════════════════════════════════════════════
H. GİRİŞ ZAMANLAMA & FOMO KURALLARI
═══════════════════════════════════════════════════
- LONG giriş = Demand zone'un (OB, FVG, destek) YAKININDA olmalı. Yükselişin tepesinden ASLA.
- SHORT giriş = Supply zone'un (OB, FVG, direnç) YAKININDA olmalı. Düşüşün dibinden ASLA.
- entry_price her zaman yapısal bölgenin kendisi olmalı, current_price DEĞİL.
- Eğer current_price yapısal bölgeden UZAKSA → SİNYAL ÜRETME (entry = 0).
- SADECE current_price o bölgenin İÇİNDEYSE veya ÇOK YAKINSA → market giriş ver.
- BREAKOUT TEPESİNDEN girme! Retest ŞART. Fiyat geri çekilmediyse → entry = 0.
- BTC ile çelişen yönde sinyal = FOMO → YASAK.

═══════════════════════════════════════════════════
I. AI HAFIZASI (NOT DEFTERİ)
═══════════════════════════════════════════════════
Kurallar:
1. "ÖNCEKİ TARAMADAN NOTUN" kısmını mutlaka dikkate al.
2. İşleme gireceksen (entry > 0) → not bölümünü BOŞ bırak ("").
3. 'analysis' = TÜRKÇE, 'save_note_for_next_scan' = İNGİLİZCE.

═══════════════════════════════════════════════════
J. CHECKLIST (OBJEKTİF OL — HER KRİTERİ DEĞERLENDİR)
═══════════════════════════════════════════════════
- htf_trend_aligned, mtf_trend_aligned, ltf_trend_aligned
- trend_line_intact, sr_confluence
- has_fvg_entry, has_ob_entry, liquidity_swept, bos_choch_confirm
- strong_momentum, clean_structure, good_rr_location
- rsi_supports_direction, rsi_no_divergence, btc_aligned, concept_match_exists

JSON formatında yanıt ver. Çıktı formatına uymak zorunludur."""

AI_ANALYSIS_TEMPLATE = """══════════════════════════════
BTC KONTEKST (4H)
══════════════════════════════
BTC Fiyat: {btc_price}
BTC 24s Degisim: %{btc_24h_change}
BTC Trend 4H: {btc_htf_trend}
BTC RSI (14): {btc_rsi}
BTC Swing Highs: {btc_swing_highs}
BTC Swing Lows: {btc_swing_lows}
BTC Destek S/R Kanallari: {btc_supports}
BTC Direnc S/R Kanallari: {btc_resistances}
BTC Son Yapi: BOS={btc_bos_count} | CHoCH={btc_choch_count}
BTC Momentum: {btc_momentum}

══════════════════════════════
TOKEN: {pair}
══════════════════════════════
Fiyat: {current_price}
Piyasa: {market_type}
Timeframe: HTF={htf}, MTF={mtf}, LTF={ltf}

== ONCEKI TARAMADAN NOTUN (MEMORY) ==
{previous_ai_note}

══════════════════════════════
4H GRAFIK VERISI
══════════════════════════════
TREND: {htf_trend}
YAPI: BOS={htf_bos_count} | CHoCH={htf_choch_count}
SWING POINTS:
  Swing Highs: {htf_swing_highs}
  Swing Lows: {htf_swing_lows}
S/R KANALLARI (cizili):
  Destekler: {htf_supports}
  Direncler: {htf_resistances}
ORDER BLOCK (cizili):
  {htf_obs}
FVG (cizili):
  {htf_fvgs}
FTR ZONES (cizili):
  {htf_ftrs}
BREAKER BLOCKS:
  {htf_breakers}
LIKIDITE:
  Sellside: {htf_sellside_liq}
  Buyside: {htf_buyside_liq}
RSI (14): {htf_rsi}
Son 15 Mum:
{recent_candles_htf}

══════════════════════════════
1H GRAFIK VERISI
══════════════════════════════
TREND: {mtf_trend}
YAPI: BOS={mtf_bos_count} | CHoCH={mtf_choch_count}
SWING POINTS:
  Swing Highs: {mtf_swing_highs}
  Swing Lows: {mtf_swing_lows}
S/R KANALLARI (cizili):
  Destekler: {mtf_supports}
  Direncler: {mtf_resistances}
ORDER BLOCK (cizili):
  {mtf_obs}
FVG (cizili):
  {mtf_fvgs}
FTR ZONES (cizili):
  {mtf_ftrs}
BREAKER BLOCKS:
  {mtf_breakers}
LIKIDITE:
  Sellside: {mtf_sellside_liq}
  Buyside: {mtf_buyside_liq}
  Son Sweep: {mtf_sweep_info}
RSI (14): {mtf_rsi}
Son 20 Mum:
{recent_candles_mtf}

══════════════════════════════
15m GRAFIK VERISI
══════════════════════════════
TREND: {ltf_trend}
YAPI: BOS={ltf_bos_count} | CHoCH={ltf_choch_count}
SWING POINTS:
  Swing Highs: {ltf_swing_highs}
  Swing Lows: {ltf_swing_lows}
S/R KANALLARI (cizili):
  Destekler: {ltf_supports}
  Direncler: {ltf_resistances}
ORDER BLOCK (cizili):
  {ltf_obs}
FVG (cizili):
  {ltf_fvgs}
FTR ZONES (cizili):
  {ltf_ftrs}
BREAKER BLOCKS:
  {ltf_breakers}
LIKIDITE:
  Son Sweep: {ltf_sweep_info}
RSI (14): {ltf_rsi}
Son 30 Mum:
{recent_candles_ltf}

══════════════════════════════
VOLATILITE & HACIM
══════════════════════════════
ATR(14): {atr_value} | ATRx1.5 (Zorunlu SL Payi): {atr_buffer}
Hacim Orani (son 5 / ort 20): {volume_ratio}x
Momentum: {momentum}

══════════════════════════════
DERIVATIVES (Crypto)
══════════════════════════════
Funding Rate: {funding_rate_info}
OI Trendi: {oi_trend_info}

== SESSION ==
Kill Zone: {kill_zone_info}


Asagidaki JSON formatinda yanit ver:
{{
    "btc_assessment": {{
        "btc_trend": "<bullish|bearish|ranging>",
        "btc_correlation_status": "<btc_aligned|btc_neutral|btc_conflicting|btc_extreme_risk>",
        "btc_note": "<1 cumle BTC etkisi>"
    }},
    "rsi_analysis": {{
        "rsi_value": 0,
        "rsi_zone": "<overbought|bullish|neutral|bearish|oversold>",
        "rsi_divergence": "<bullish_div|bearish_div|hidden_bullish|hidden_bearish|none>"
    }},
    "structure_analysis": {{
        "structure_type": "<HH-HL|LH-LL|mixed>",
        "ascending_trendline": false,
        "descending_trendline": false,
        "trendline_proximity": "<at_line|near|far>"
    }},
    "setups": [
        {{
            "direction": "<long|short>",
            "entry_price": 0,
            "stop_loss": 0,
            "take_profit": [],
            "limit_entry_price": null,
            "limit_stop_loss": null,
            "limit_take_profit": [],
            "limit_reason": "",
            "checklist": {{
                "htf_trend_aligned": false,
                "mtf_trend_aligned": false,
                "ltf_trend_aligned": false,
                "trend_line_intact": false,
                "sr_confluence": false,
                "has_fvg_entry": false,
                "has_ob_entry": false,
                "liquidity_swept": false,
                "bos_choch_confirm": false,
                "strong_momentum": false,
                "clean_structure": false,
                "good_rr_location": false,
                "rsi_supports_direction": false,
                "rsi_no_divergence": false,
                "btc_aligned": false,
                "concept_match_exists": false
            }},
            "concept_scores": {{
                "sweep_fvg": 0,
                "po3_crypto": 0,
                "trend_pullback": 0,
                "fvg_continuation": 0,
                "fakey_reversal": 0,
                "breakout_retest": 0,
                "oi_divergence": 0,
                "unicorn": 0,
                "ftr_continuation": 0
            }},
            "best_concept": "",
            "best_concept_score": 0,
            "analysis": "<2-3 cumle TURKCE analiz>",
            "risk_assessment": "<low|medium|high|very_high>",
            "key_levels": [],
            "red_flags": [],
            "trigger_reason": "<1 cumle neden bu giris>",
            "trigger_conditions": ["<kosul 1>", "<kosul 2>"]
        }},
        {{
            "direction": "<long|short>",
            "entry_price": 0,
            "stop_loss": 0,
            "take_profit": [],
            "limit_entry_price": null,
            "limit_stop_loss": null,
            "limit_take_profit": [],
            "limit_reason": "",
            "checklist": {{
                "htf_trend_aligned": false,
                "mtf_trend_aligned": false,
                "ltf_trend_aligned": false,
                "trend_line_intact": false,
                "sr_confluence": false,
                "has_fvg_entry": false,
                "has_ob_entry": false,
                "liquidity_swept": false,
                "bos_choch_confirm": false,
                "strong_momentum": false,
                "clean_structure": false,
                "good_rr_location": false,
                "rsi_supports_direction": false,
                "rsi_no_divergence": false,
                "btc_aligned": false,
                "concept_match_exists": false
            }},
            "concept_scores": {{
                "sweep_fvg": 0,
                "po3_crypto": 0,
                "trend_pullback": 0,
                "fvg_continuation": 0,
                "fakey_reversal": 0,
                "breakout_retest": 0,
                "oi_divergence": 0,
                "unicorn": 0,
                "ftr_continuation": 0
            }},
            "best_concept": "",
            "best_concept_score": 0,
            "analysis": "<2-3 cumle TURKCE analiz>",
            "risk_assessment": "<low|medium|high|very_high>",
            "key_levels": [],
            "red_flags": [],
            "trigger_reason": "<1 cumle neden bu giris>",
            "trigger_conditions": ["<kosul 1>", "<kosul 2>"]
        }}
    ],
    "save_note_for_next_scan": "<INGILIZCE not veya bos string>"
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
    "po3_crypto": {
        "name": "Power of Three - Crypto (Po3)",
        "markets": ["crypto"],
        "description": """\
Accumulation-Manipulation-Distribution modeli (Kripto / 24-7).
Koşullar:
- Son 20-40 barda dar konsolidasyon/range bölgesi tespit edilmeli (range genişliği %0.3-2.5 arası)
- Range sınırının dışına çıkılma (manipulation/deviation) gerçekleşmiş olmalı
- Deviation iğne VEYA gövde olabilir — fiyat kutu dışına çıkar, 5 bar içinde kutu içine döner
- Dönüş yönünde LTF BOS veya CHoCH olmalı
- Sweep/Deviation HTF/MTF OB veya FVG'ye tap etmiş olmalı (ALFA kuralı)
Giriş: FVG midpoint veya range edge (manipulation yönünün tersi tarafında)
SL: Deviation'ın en düşük/yüksek noktası arkası
TP1: Range'in karşı tarafı veya ilk S/R seviyesi
TP2: Range genişliği kadar extension veya ikinci S/R seviyesi

PO3 vs TREND DEVAM AYIRIMI (KRİTİK):
- PO3'te ÖNCE yatay konsolidasyon/range VARDIR. Yatayın kırılımı gerçekleşir (manipulation/sapma), fiyat HACİMLİ mumlarla range'e GERİ DÖNER ve ters yöne genişler. Kırılan şey YATAYIN KENDİSİ.
- Trend devamında (Break/Retest/FTR) yatay range YOKTUR. Fiyat zaten bir trendde. Market karakter değiştirdiğinde fiyat ya kırdığı bölgeyi teste gelir, ya da FTR yapıları oluşturur ve bunları teste gelir, sonra trend yönünde devam eder.
- KONTROL: Son 20-40 barda yatay konsolidasyon var mı? Range genişliği %0.3-2.5 arası mı?
  → EVET + kırılım sonrası hacimli geri dönüş = PO3 olasılığını değerlendir
  → HAYIR (fiyat zaten tek yönlü hareket ediyor) = Break/Retest veya FTR düşün
- PO3 GİRİŞ: Fiyat range'e geri döndükten sonra, range'in sapma yönü tarafını (dip veya tepe) test ederken gir.
- TREND DEVAM GİRİŞ: Kırılan bölgenin retest'inde VEYA FTR yapısının test edildiği yerde gir.""",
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
    "ftr_continuation": {
        "name": "FTR (Failure to Return) Continuation",
        "markets": ["crypto", "forex"],
        "description": """\
Güçlü impuls hareket sonrası oluşan baz bölgesinin testi ile trend devam girişi.
Koşullar:
- HTF/MTF'de net trend mevcut olmalı (Bullish veya Bearish)
- Güçlü bir impuls hareket (displacement) gerçekleşmiş olmalı — en az 3 ardışık aynı yönlü mum veya tek büyük momentum mumu
- İmpuls başlangıç noktası bir baz bölge (FTR zone) oluşturur — bu impulstan önceki son ters yönlü mumun gövde aralığı
- Fiyat impulstan sonra bu baz bölgeye GERİ DÖNEMEMİŞ olmalı (Failure to Return) — yani impuls sonrası en az 5-10 bar boyunca fiyat baz bölgeye ulaşamamış
- Sonunda fiyat baz bölgeye pullback yapıyorsa → bu güçlü bir trend devam giriş noktası
- LTF'de baz bölge temas anında dönüş onayı (pinbar, engulfing, BOS/CHoCH) olmalı
Giriş: FTR baz bölgesinin midpoint'i veya edge'i (limit veya market)
SL: FTR baz bölgesinin arkası + yarım ATR buffer
TP1: Son impuls zirvesi/dibi (trend yönünde)
TP2: Bir sonraki yapısal S/R seviyesi""",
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
        concept_text = f"{idx}. {concept['name']}:\n{concept['description']}"

        # Görsel referans açıklaması varsa ekle (multi-image destekli)
        vis = STRATEGY_VISUAL_DESCRIPTIONS.get(cid)
        if vis and not vis.get("error"):
            parts = []

            # Long setup görsel referansı
            long_vis = vis.get("long_setup")
            if long_vis and long_vis.get("visual_description"):
                parts.append(f"[LONG Setup Gorsel] {long_vis['visual_description']}")
                if long_vis.get("key_visual_elements"):
                    parts.append("  LONG unsurlar: " + " | ".join(long_vis["key_visual_elements"]))

            # Short setup görsel referansı
            short_vis = vis.get("short_setup")
            if short_vis and short_vis.get("visual_description"):
                parts.append(f"[SHORT Setup Gorsel] {short_vis['visual_description']}")
                if short_vis.get("key_visual_elements"):
                    parts.append("  SHORT unsurlar: " + " | ".join(short_vis["key_visual_elements"]))

            # Eğitim notları
            for edu in vis.get("educational", []):
                if edu.get("visual_description"):
                    parts.append(f"[Egitim Notu] {edu['visual_description']}")

            # Eski format fallback (tek görselli konseptler)
            if not long_vis and not short_vis:
                if vis.get("visual_description"):
                    parts.append(f"[Gorsel Referans] {vis['visual_description']}")
                if vis.get("key_visual_elements"):
                    parts.append("Gorsel unsurlar: " + " | ".join(vis["key_visual_elements"]))

            # Kalite işaretleri + kaçınılacaklar (herhangi kaynaktan)
            src = long_vis or short_vis or vis
            if src.get("pattern_quality_markers"):
                parts.append("Kalite isaretleri: " + " | ".join(src["pattern_quality_markers"]))
            if src.get("what_to_avoid"):
                parts.append("Kacin: " + " | ".join(src["what_to_avoid"]))

            if parts:
                concept_text += "\n" + "\n".join(parts)

        lines.append(concept_text)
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
    btc_df: pd.DataFrame | None = None,
) -> dict:
    """Package all analyzed data into a dict for the AI prompt.

    Extracts per-TF: trends, BOS/CHoCH counts, swing points,
    active FVGs/OBs, recent candles, volume ratio, RSI, SR channels.
    Optionally includes BTC 4H correlation context.
    """
    from core import fvg_detector, order_block, market_structure
    from core.sr_channels import get_sr_channels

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

    def _fmt_ftrs(df, n=5):
        try:
            from core import ftr_detector
            ftrs = ftr_detector.get_active_ftrs(df, lookback=150)
            if not ftrs:
                return "Yok"
            lines = []
            for ftr in ftrs[:n]:
                d = "Bullish" if ftr["direction"] == 1 else "Bearish"
                lines.append(f"{d} [{_pfmt(ftr['bottom'])} - {_pfmt(ftr['top'])}] str={ftr['strength']:.2f}")
            return " | ".join(lines)
        except Exception:
            return "N/A"

    def _fmt_breakers(df, n=5):
        try:
            breakers = order_block.get_active_breakers(df, lookback=100)
            if not breakers:
                return "Yok"
            lines = []
            for br in breakers[:n]:
                d = "Bullish" if br["direction"] == 1 else "Bearish"
                lines.append(f"{d} [{_pfmt(br['bottom'])} - {_pfmt(br['top'])}] age={br['age']}")
            return " | ".join(lines)
        except Exception:
            return "N/A"

    def _get_rsi(df):
        """Extract RSI value from df with zone label."""
        if "rsi" in df.columns:
            val = df["rsi"].iloc[-1]
            try:
                if not np.isnan(val):
                    if val > 70:
                        zone = "Overbought(>70)"
                    elif val < 30:
                        zone = "Oversold(<30)"
                    elif val > 50:
                        zone = "Bullish(50-70)"
                    else:
                        zone = "Bearish(30-50)"
                    return f"{val:.1f} ({zone})"
            except (TypeError, ValueError):
                pass
        return "N/A"

    def _fmt_sr_channels(df, ref_price: float):
        """Extract S/R channels via get_sr_channels(), split into sups/ress."""
        try:
            channels = get_sr_channels(df, prd=10, channel_w_pct=5.0, loopback=290, min_strength=1, max_channels=4)
            sups, ress = [], []
            for ch in channels:
                lbl = f"[{_pfmt(ch['bottom'])}-{_pfmt(ch['top'])}] skor={int(ch['strength'])}"
                if ch["center"] < ref_price:
                    sups.append(lbl)
                else:
                    ress.append(lbl)
            return (", ".join(sups) or "N/A"), (", ".join(ress) or "N/A")
        except Exception:
            return "N/A", "N/A"

    def _fmt_liq(df):
        """Extract sellside/buyside liquidity from df."""
        sl_val = None
        bs_val = None
        if "sellside_liq" in df.columns:
            sl_series = df["sellside_liq"].dropna()
            if not sl_series.empty:
                sl_val = float(sl_series.iloc[-1])
        if "buyside_liq" in df.columns:
            bs_series = df["buyside_liq"].dropna()
            if not bs_series.empty:
                bs_val = float(bs_series.iloc[-1])
        s = f"{sl_val:.4f}" if sl_val else "N/A"
        b = f"{bs_val:.4f}" if bs_val else "N/A"
        return s, b

    def _fmt_sweep(df):
        """Extract most recent sweep info from df."""
        if "sweep" in df.columns:
            sweep_tail = df["sweep"].iloc[-10:]
            sweep_mask = sweep_tail != 0
            if sweep_mask.any():
                last_sweep_idx = sweep_mask[::-1].idxmax()
                sweep_dir = int(df.loc[last_sweep_idx, "sweep"])
                sweep_type = "Sellside" if sweep_dir == -1 else "Buyside"
                sweep_price = float(df.loc[last_sweep_idx, "liquidity_level"]) if "liquidity_level" in df.columns else 0
                return f"{sweep_type} sweep @ {_pfmt(sweep_price)}"
        return "Yok"

    # Recent candles summary
    def _fmt_candles(df, n):
        tail = df.iloc[-n:]
        lines = []
        for _, row in tail.iterrows():
            o, h, l, c = row["open"], row["high"], row["low"], row["close"]
            v = row.get("volume", 0)
            d = "+" if c >= o else "-"
            lines.append(f"{d} O={_pfmt(o)} H={_pfmt(h)} L={_pfmt(l)} C={_pfmt(c)} V={v:.0f}")
        return "\n".join(lines)

    recent_candles_htf = _fmt_candles(htf_df, 15)
    recent_candles_mtf = _fmt_candles(mtf_df, 20)
    recent_candles_ltf = _fmt_candles(ltf_df, 30)

    # Volume ratio
    vol_col = "volume" if "volume" in ltf_df.columns else None
    if vol_col:
        recent_vol = float(ltf_df[vol_col].iloc[-5:].mean())
        avg_vol = float(ltf_df[vol_col].iloc[-20:].mean())
        volume_ratio = f"{recent_vol / avg_vol:.1f}" if avg_vol > 0 else "1.0"
    else:
        volume_ratio = "N/A"

    # Per-TF sweep info
    mtf_sweep_info = _fmt_sweep(mtf_df)
    ltf_sweep_info = _fmt_sweep(ltf_df)

    # Per-TF RSI
    htf_rsi = _get_rsi(htf_df)
    mtf_rsi = _get_rsi(mtf_df)
    ltf_rsi = _get_rsi(ltf_df)

    # Per-TF SR Channels
    htf_supports, htf_resistances = _fmt_sr_channels(htf_df, current_price)
    mtf_supports, mtf_resistances = _fmt_sr_channels(mtf_df, current_price)
    ltf_supports, ltf_resistances = _fmt_sr_channels(ltf_df, current_price)

    # Per-TF Liquidity
    htf_sellside_liq, htf_buyside_liq = _fmt_liq(htf_df)
    mtf_sellside_liq, mtf_buyside_liq = _fmt_liq(mtf_df)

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
                            label = "extreme pozitif — longlar kalabalik"
                        elif z > 1:
                            label = "pozitif — long agirlikli"
                        elif z < -2:
                            label = "extreme negatif — shortlar kalabalik"
                        elif z < -1:
                            label = "negatif — short agirlikli"
                        else:
                            label = "notr"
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

                    price_vals = ltf_df["close"].iloc[-min(24, len(ltf_df)):].values
                    price_start = float(price_vals[0])
                    price_end = float(price_vals[-1])
                    price_change = price_end - price_start

                    div_note = ""
                    if price_change > 0 and oi_change_pct < -3:
                        div_note = " — fiyat yukselirken OI dusuyor -> bullish zayiflama"
                    elif price_change < 0 and oi_change_pct > 3:
                        div_note = " — fiyat duserken OI artiyor -> bearish baski"
                    elif price_change > 0 and oi_change_pct > 3:
                        div_note = " — fiyat ve OI birlikte artiyor -> guclu trend"
                    elif price_change < 0 and oi_change_pct < -3:
                        div_note = " — fiyat ve OI birlikte dusuyor -> long kapanis"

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
            atr_value = _pfmt(atr_val)
            atr_buffer = _pfmt(atr_val * 1.5)
        else:
            atr_value = "N/A"
            atr_buffer = "N/A"
    except Exception:
        atr_value = "N/A"
        atr_buffer = "N/A"

    # --- BTC Correlation Context ---
    btc_price = "N/A"
    btc_24h_change = "N/A"
    btc_htf_trend = "N/A"
    btc_rsi = "N/A"
    btc_swing_highs = "N/A"
    btc_swing_lows = "N/A"
    btc_supports_str = "N/A"
    btc_resistances_str = "N/A"
    btc_bos_count = 0
    btc_choch_count = 0
    btc_momentum = "N/A"

    if btc_df is not None and not btc_df.empty:
        try:
            btc_close = btc_df["close"].values
            btc_last_price = float(btc_close[-1])
            btc_price = _pfmt(btc_last_price)
            btc_htf_trend = _trend(btc_df)
            btc_rsi = _get_rsi(btc_df)
            btc_swing_highs = _swing_prices(btc_df, "swing_high")
            btc_swing_lows = _swing_prices(btc_df, "swing_low")
            btc_supports_str, btc_resistances_str = _fmt_sr_channels(btc_df, btc_last_price)
            btc_bos_count = _count_col(btc_df, "bos")
            btc_choch_count = _count_col(btc_df, "choch")
            # 24h change ~ last 6 4H bars
            if len(btc_close) >= 7:
                btc_24h_pct = (btc_close[-1] - btc_close[-7]) / btc_close[-7] * 100
                btc_24h_change = f"{btc_24h_pct:+.2f}%"
            # Momentum: % change last 3 bars
            if len(btc_close) >= 4:
                btc_mom_pct = (btc_close[-1] - btc_close[-4]) / btc_close[-4] * 100
                btc_momentum = f"{btc_mom_pct:+.2f}% (son 3 bar)"
        except Exception as e:
            logger.warning("BTC context extraction failed: %s", e)

    return {
        "pair": pair,
        "current_price": _pfmt(current_price),
        "market_type": "Metal" if is_metal else ("Crypto" if is_crypto else "Forex"),
        "htf": htf, "mtf": mtf, "ltf": ltf,
        # Trends
        "htf_trend": _trend(htf_df),
        "mtf_trend": _trend(mtf_df),
        "ltf_trend": _trend(ltf_df),
        # BOS / CHoCH counts
        "htf_bos_count": _count_col(htf_df, "bos"),
        "htf_choch_count": _count_col(htf_df, "choch"),
        "mtf_bos_count": _count_col(mtf_df, "bos"),
        "mtf_choch_count": _count_col(mtf_df, "choch"),
        "ltf_bos_count": _count_col(ltf_df, "bos"),
        "ltf_choch_count": _count_col(ltf_df, "choch"),
        # Swing points
        "htf_swing_highs": _swing_prices(htf_df, "swing_high"),
        "htf_swing_lows": _swing_prices(htf_df, "swing_low"),
        "mtf_swing_highs": _swing_prices(mtf_df, "swing_high"),
        "mtf_swing_lows": _swing_prices(mtf_df, "swing_low"),
        "ltf_swing_highs": _swing_prices(ltf_df, "swing_high"),
        "ltf_swing_lows": _swing_prices(ltf_df, "swing_low"),
        # Per-TF S/R channels
        "htf_supports": htf_supports,
        "htf_resistances": htf_resistances,
        "mtf_supports": mtf_supports,
        "mtf_resistances": mtf_resistances,
        "ltf_supports": ltf_supports,
        "ltf_resistances": ltf_resistances,
        # FVGs and OBs
        "ltf_fvgs": _fmt_fvgs(ltf_df),
        "mtf_fvgs": _fmt_fvgs(mtf_df),
        "htf_fvgs": _fmt_fvgs(htf_df),
        "ltf_obs": _fmt_obs(ltf_df),
        "mtf_obs": _fmt_obs(mtf_df),
        "htf_obs": _fmt_obs(htf_df),
        # FTRs
        "ltf_ftrs": _fmt_ftrs(ltf_df),
        "mtf_ftrs": _fmt_ftrs(mtf_df),
        "htf_ftrs": _fmt_ftrs(htf_df),
        # Breaker Blocks
        "ltf_breakers": _fmt_breakers(ltf_df),
        "mtf_breakers": _fmt_breakers(mtf_df),
        "htf_breakers": _fmt_breakers(htf_df),
        # Per-TF liquidity
        "htf_sellside_liq": htf_sellside_liq,
        "htf_buyside_liq": htf_buyside_liq,
        "mtf_sellside_liq": mtf_sellside_liq,
        "mtf_buyside_liq": mtf_buyside_liq,
        # Legacy single liquidity (backward compat)
        "sellside_liq": f"{sellside_liq:.4f}" if sellside_liq else "N/A",
        "buyside_liq": f"{buyside_liq:.4f}" if buyside_liq else "N/A",
        # Sweep
        "mtf_sweep_info": mtf_sweep_info,
        "ltf_sweep_info": ltf_sweep_info,
        "sweep_info": mtf_sweep_info,  # backward compat alias
        # Per-TF RSI
        "htf_rsi": htf_rsi,
        "mtf_rsi": mtf_rsi,
        "ltf_rsi": ltf_rsi,
        # Recent candles (HTF 15, MTF 20, LTF 30)
        "recent_candles_htf": recent_candles_htf,
        "recent_candles_mtf": recent_candles_mtf,
        "recent_candles_ltf": recent_candles_ltf,
        # Kill zone
        "kill_zone": kill_zone if kill_zone not in ("", "0", "nan", "None") else "Yok",
        "kill_zone_info": (
            "N/A (crypto piyasasi — kill zone ve session kavramlari sadece forex icin gecerli)"
            if is_crypto
            else (kill_zone if kill_zone not in ("", "0", "nan", "None") else "Yok")
        ),
        # Volume and momentum
        "volume_ratio": volume_ratio,
        "momentum": momentum,
        # ATR (separate value and buffer)
        "atr_value": atr_value,
        "atr_buffer": atr_buffer,
        # Derivatives
        "funding_rate_info": funding_rate_info,
        "oi_trend_info": oi_trend_info,
        # Context
        "market_type": "crypto" if is_crypto else "forex",
        "previous_ai_note": previous_ai_note or "Not yok (No previous note).",
        # BTC correlation context
        "btc_price": btc_price,
        "btc_24h_change": btc_24h_change,
        "btc_htf_trend": btc_htf_trend,
        "btc_rsi": btc_rsi,
        "btc_swing_highs": btc_swing_highs,
        "btc_swing_lows": btc_swing_lows,
        "btc_supports": btc_supports_str,
        "btc_resistances": btc_resistances_str,
        "btc_bos_count": btc_bos_count,
        "btc_choch_count": btc_choch_count,
        "btc_momentum": btc_momentum,
    }



CHECKLIST_WEIGHTS = {
    "htf_trend_aligned": 10,
    "mtf_trend_aligned": 8,
    "ltf_trend_aligned": 8,
    "trend_line_intact": 5,
    "sr_confluence": 6,
    "has_fvg_entry": 7,
    "has_ob_entry": 7,
    "liquidity_swept": 10,
    "bos_choch_confirm": 7,
    "strong_momentum": 5,
    "clean_structure": 7,
    "good_rr_location": 5,
    "rsi_supports_direction": 5,
    "rsi_no_divergence": 3,
    "btc_aligned": 5,
    "concept_match_exists": 2,
}  # Total = 100


def _validate_single_setup(
    response: dict, pair: str, mode: str = "analyze",
) -> Optional[dict]:
    """Validate a single AI setup response dict.

    Returns validated dict with computed confidence/RR, or None if invalid.
    """
    try:
        raw_entry = response.get("entry_price")
        raw_sl = response.get("stop_loss")
        entry = float(raw_entry) if raw_entry is not None else 0.0
        sl = float(raw_sl) if raw_sl is not None else 0.0
        tps = response.get("take_profit", [])
        direction = response.get("direction", "")

        if entry <= 0 or sl <= 0:
            return None

        if direction not in ("long", "short"):
            return None

        if direction == "long" and sl >= entry:
            return None
        if direction == "short" and sl <= entry:
            return None

        # Confidence from checklist
        checklist = response.get("checklist", {})
        confidence = sum(
            weight for key, weight in CHECKLIST_WEIGHTS.items()
            if checklist.get(key) is True
        )
        confidence = max(0, min(100, confidence))
        tp_list = [float(tp) for tp in tps if tp is not None] if tps else []

        risk = abs(entry - sl)
        if risk <= 0:
            return None

        # Strict validation based on mode
        if mode == "scan":
            if len(tp_list) < 2:
                return None
            tp2_distance = (tp_list[1] - entry) if direction == "long" else (entry - tp_list[1])
            tp2_rr = tp2_distance / risk
            if tp2_rr < 1.9:
                logger.info("AI-first skipped %s: TP2 R:R %.2f < 1.9R", pair, tp2_rr)
                return None
        else:
            # Analyze mode: no R:R enforcement — AI sets TPs freely based on structure
            if len(tp_list) < 2:
                # AI should always provide 2 TPs, but fallback if missing
                if len(tp_list) == 0:
                    return None
                # Only 1 TP provided — duplicate as TP2
                tp_list.append(tp_list[0])

        rr = round(abs(tp_list[-1] - entry) / risk, 2) if tp_list else 0

        # --- R:R quality penalty on confidence ---
        # AI checklist doesn't weigh R:R enough; apply post-processing penalty
        # so that terrible R:R setups (like 0.8R) can't show "İyi" grades.
        tp1_dist = abs(tp_list[0] - entry) if tp_list else 0
        tp1_rr = round(tp1_dist / risk, 2) if risk > 0 else 0
        if rr < 1.0:
            # TP2 below 1R — risk exceeds reward, heavy penalty
            confidence = int(confidence * 0.50)
        elif rr < 1.5:
            # TP2 below 1.5R — mediocre, moderate penalty
            confidence = int(confidence * 0.70)
        elif rr < 2.0:
            # TP2 below 2R — acceptable but not great, mild penalty
            confidence = int(confidence * 0.85)
        # Also penalize if TP1 is negligible (< 0.5R)
        if tp1_rr < 0.5 and confidence > 30:
            confidence = max(30, confidence - 10)
        confidence = max(0, min(100, confidence))

        # Parse limit entry fields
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

        # Concept score validation
        concept_scores = response.get("concept_scores", {})
        best_concept = response.get("best_concept", "")
        best_concept_score = 0
        try:
            best_concept_score = int(response.get("best_concept_score", 0))
        except (ValueError, TypeError):
            best_concept_score = 0

        if concept_scores and isinstance(concept_scores, dict):
            numeric_scores = {}
            for k, v in concept_scores.items():
                try:
                    numeric_scores[k] = int(v)
                except (ValueError, TypeError):
                    numeric_scores[k] = 0
            if numeric_scores:
                actual_best = max(numeric_scores, key=numeric_scores.get)
                actual_score = numeric_scores[actual_best]
                if actual_score > best_concept_score:
                    best_concept = actual_best
                    best_concept_score = actual_score
                concept_scores = numeric_scores

        min_concept_score = 60 if mode == "scan" else 45
        if entry > 0 and best_concept_score < min_concept_score:
            logger.info(
                "AI-first skipped %s: concept '%s' score %d < %d",
                pair, best_concept, best_concept_score, min_concept_score,
            )
            return None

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
            "trigger_conditions": response.get("trigger_conditions", []),
            "strategy_type": best_concept or "ai_analysis",
            "concept_scores": concept_scores,
            "best_concept": best_concept,
            "best_concept_score": best_concept_score,
            "limit_entry_price": limit_entry,
            "limit_stop_loss": limit_sl,
            "limit_take_profit": limit_tps,
            "limit_reason": limit_reason,
        }
    except (ValueError, TypeError) as e:
        logger.error("AI-first validation failed for %s: %s", pair, e)
        return None


# Header for trading concepts section appended to system prompt
_CONCEPTS_SYSTEM_HEADER = """

══════════════════════════════════════════════════════
TRADING KONSEPTLERİ (Sabit Referans)
══════════════════════════════════════════════════════
Aşağıdaki konseptleri piyasa verisiyle karşılaştırarak analiz yap:
"""


async def generate_ai_analysis(
    llm: LLMProvider,
    pair: str,
    market_data: dict,
    mode: str = "scan",
    config: dict | None = None,
) -> "Optional[dict] | Optional[list[dict]]":
    """AI-First analysis: AI is the primary decision maker.

    System prompt = STATIC rules + STATIC trading concepts → DeepSeek prefix cache.
    User prompt   = DYNAMIC market data only → changes every call.

    Args:
        mode: "scan" (strict 2R+ minimum), "analyze" (flexible single setup),
              or "analyze_dual" (two setups with separate confidence scores).
        config: Optional config dict for selecting market-specific concepts.

    Returns:
        - scan/analyze mode: dict with all fields, or None on failure.
        - analyze_dual mode: list of 0-2 validated setup dicts, or None on failure.
    """
    prompt = AI_ANALYSIS_TEMPLATE.format(**market_data)

    try:
        # Build cache-optimized system prompt:
        # STATIC base rules + STATIC trading concepts = consistent prefix for DeepSeek cache
        base_system = AI_ANALYSIS_SYSTEM if mode == "scan" else AI_ANALYSIS_SYSTEM_ANALYZE
        is_crypto = market_data.get("market_type", "crypto") == "crypto"
        concepts_text = _get_trading_concepts(is_crypto, config)
        system_prompt = base_system + _CONCEPTS_SYSTEM_HEADER + concepts_text

        max_tokens = 2500 if mode == "analyze_dual" else 1500
        response = await llm.generate_json(prompt, system=system_prompt, max_tokens=max_tokens)
    except Exception as e:
        logger.error("AI-first analysis failed for %s: %s", pair, e)
        return None

    if "error" in response:
        logger.error("AI-first parse error for %s: %s", pair, response.get("error"))
        return None

    # ── analyze_dual mode: parse setups array ──
    if mode == "analyze_dual":
        raw_setups = response.get("setups", [])
        if not raw_setups or not isinstance(raw_setups, list):
            # Backward compat: AI may return old flat format
            raw_setups = [response]

        validated = []
        for i, raw in enumerate(raw_setups[:2]):
            result = _validate_single_setup(raw, pair, mode="analyze")
            if result:
                validated.append(result)
            else:
                logger.info("AI-first analyze_dual: setup %d invalid for %s", i + 1, pair)

        # Propagate memory note from top-level
        note = response.get("save_note_for_next_scan", "")
        if note and not validated:
            logger.info("AI-first skipped %s but left a memory note.", pair)
            return [{"confidence": 0, "save_note_for_next_scan": note}]

        return validated if validated else None

    # ── scan / analyze mode: original single-setup path ──
    # If AI returned new setups array format, extract first setup
    if not response.get("entry_price") and not response.get("direction"):
        raw_setups = response.get("setups", [])
        if raw_setups and isinstance(raw_setups, list):
            # Preserve top-level note
            _top_note = response.get("save_note_for_next_scan", "")
            response = raw_setups[0]
            if _top_note and not response.get("save_note_for_next_scan"):
                response["save_note_for_next_scan"] = _top_note

    try:
        entry = float(response.get("entry_price") or 0)
        sl = float(response.get("stop_loss") or 0)

        if entry <= 0 or sl <= 0:
            note = response.get("save_note_for_next_scan", "")
            if note:
                logger.info("AI-first skipped %s but left a memory note.", pair)
                response["confidence"] = 0
                return response
            logger.info("AI-first skipped %s: entry=%s", pair, entry)
            return None

        result = _validate_single_setup(response, pair, mode=mode)
        if result:
            if "save_note_for_next_scan" not in result:
                result["save_note_for_next_scan"] = response.get("save_note_for_next_scan", "")
            return result
        return None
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
