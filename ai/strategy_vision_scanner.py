"""
Strateji Görsel Referans Tarayıcı
==================================
Her strateji için bir referans grafik görseli alır, Grok vision ile analiz eder
ve sonuçları config/strategy_descriptions.json dosyasına kaydeder.

Kullanım:
    python ai/strategy_vision_scanner.py          # Yalnızca yeni görselleri tara
    python ai/strategy_vision_scanner.py --force  # Hepsini yeniden tara

Görsel isimlendirme kuralı:
    config/strategy_images/{strategy_id}.png   veya   .jpg

Desteklenen strateji ID'leri:
    sweep_fvg, po3_crypto, fvg_continuation, fakey_reversal,
    breakout_retest, oi_divergence, unicorn, trend_pullback, pa_qml
"""

import asyncio
import base64
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

# ── Strateji sabitleri ──────────────────────────────────────────────────────

STRATEGY_IDS = [
    "sweep_fvg",
    "po3_crypto",
    "fvg_continuation",
    "fakey_reversal",
    "breakout_retest",
    "oi_divergence",
    "unicorn",
    "trend_pullback",
    "pa_qml",
]

STRATEGY_DISPLAY_NAMES = {
    "sweep_fvg":        "Sweep + MSS + FVG",
    "po3_crypto":       "Power of Three - Crypto (Po3)",
    "fvg_continuation": "FVG Continuation",
    "fakey_reversal":   "Fakey (False Breakout) Reversal",
    "breakout_retest":  "Breakout + Retest",
    "oi_divergence":    "OI Divergence",
    "unicorn":          "Unicorn Model (Breaker + FVG)",
    "trend_pullback":   "Trend Pullback + OB/FVG Rejection",
    "pa_qml":           "Quasimodo (QML) Structure",
}

# ── Vision prompt şablonu ───────────────────────────────────────────────────

VISION_PROMPT = """\
Sen uzman bir ICT/SMC (Inner Circle Trader / Smart Money Concepts) teknik \
analisti ve eğitimcisin.

Sana "{strategy_name}" stratejisinin referans grafik görselini gönderiyorum.

Bu görseli analiz ederek bir AI trading botu için GÖRSEL TANIM üret. Bot \
teorik kuralları zaten biliyor. Senin görevin GÖRSEL TANIM yapmak — bir \
insan gözlemcinin grafikte anında göreceği şekilde.

JSON ile yanıtla (başka metin ekleme):
{{
  "visual_description": "2-4 cümle: Patern grafikte nasıl görünüyor? Mum dizisi, hareket şekli, kritik bölgeler.",
  "key_visual_elements": ["4-8 madde: Trader'ın görmesi gereken spesifik görsel ipuçları"],
  "pattern_quality_markers": ["3-5 madde: Güçlü setup ile zayıf setup arasındaki görsel fark"],
  "what_to_avoid": ["2-4 madde: Geçersiz kılan görsel uyarı işaretleri"]
}}

Strateji: {strategy_name}
Strateji ID: {strategy_id}\
"""


# ── Yardımcı fonksiyonlar ───────────────────────────────────────────────────

def _load_config(root: Path) -> dict:
    cfg_path = root / "config" / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    grok_key = cfg.get("ai", {}).get("grok_api_key", "")
    if not grok_key:
        print("HATA: config.json icinde ai.grok_api_key bos!")
        print("Lutfen Grok API key'inizi config/config.json dosyasina ekleyin.")
        sys.exit(1)
    return cfg


def _find_images(images_dir: Path) -> dict:
    """Mevcut strateji görsellerini bul. {strategy_id: Path} döndürür."""
    found = {}
    for sid in STRATEGY_IDS:
        for ext in (".png", ".jpg", ".jpeg"):
            img = images_dir / f"{sid}{ext}"
            if img.exists():
                found[sid] = img
                break
    return found


def _encode_image(image_path: Path) -> tuple:
    """(base64_str, media_type) döndürür."""
    ext = image_path.suffix.lower()
    media_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
    b64 = base64.b64encode(image_path.read_bytes()).decode("utf-8")
    return b64, media_type


def _parse_json_response(text: str) -> dict:
    """AI yanıtından JSON çıkar (markdown kod bloğu dahil)."""
    text = text.strip()
    # Markdown kod bloğu varsa içini al
    if "```" in text:
        parts = text.split("```")
        for part in parts:
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            try:
                return json.loads(part)
            except json.JSONDecodeError:
                continue
    # Doğrudan JSON dene
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Son çare: { ... } arasını bul
        start = text.find("{")
        end = text.rfind("}") + 1
        if start != -1 and end > start:
            return json.loads(text[start:end])
        raise


# ── Ana tarama fonksiyonu ───────────────────────────────────────────────────

async def scan_strategy(client, strategy_id: str, image_path: Path) -> dict:
    """Tek bir strateji görselini Grok vision ile analiz et."""
    b64, media_type = _encode_image(image_path)
    prompt = VISION_PROMPT.format(
        strategy_name=STRATEGY_DISPLAY_NAMES.get(strategy_id, strategy_id),
        strategy_id=strategy_id,
    )
    text = await client.generate_with_image(prompt, b64, image_media_type=media_type)
    data = _parse_json_response(text)
    data["image_file"] = image_path.name
    data["scanned_at"] = datetime.now(timezone.utc).isoformat()
    return data


# ── Giriş noktası ───────────────────────────────────────────────────────────

async def main():
    root = Path(__file__).parent.parent

    cfg = _load_config(root)
    grok_key = cfg["ai"]["grok_api_key"]

    # GrokProvider'ı import et (proje modülü)
    sys.path.insert(0, str(root))
    from ai.llm_provider import GrokProvider

    client = GrokProvider(api_key=grok_key)  # model: grok-4-1-fast-non-reasoning

    # Görsel klasörünü oluştur (yoksa)
    images_dir = root / "config" / "strategy_images"
    images_dir.mkdir(parents=True, exist_ok=True)

    # Mevcut sonuçları yükle (artımlı tarama için)
    desc_path = root / "config" / "strategy_descriptions.json"
    existing: dict = {}
    if desc_path.exists():
        try:
            existing = json.loads(desc_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    # Hangi görseller mevcut?
    discovered = _find_images(images_dir)
    if not discovered:
        print(f"Gorsel bulunamadi! Lutfen gorsel dosyalarini su klasore koyun:")
        print(f"  {images_dir}")
        print(f"  Ornek: sweep_fvg.png, unicorn.png, trend_pullback.png ...")
        return

    # --force yoksa zaten taranmış olanları atla
    force = "--force" in sys.argv
    to_scan: dict = {}
    skipped = []
    for sid, img_path in discovered.items():
        already_done = sid in existing and not existing.get(sid, {}).get("error")
        if force or not already_done:
            to_scan[sid] = img_path
        else:
            skipped.append(sid)

    # Görsel olmayan stratejiler için uyarı
    missing = [sid for sid in STRATEGY_IDS if sid not in discovered]
    if missing:
        print(f"Gorsel bulunamayan stratejiler (atlaniyor): {', '.join(missing)}")

    if skipped:
        print(f"Zaten taranmis (atlaniyor): {', '.join(skipped)}")
        print("  Yeniden taramak icin: python ai/strategy_vision_scanner.py --force")

    if not to_scan:
        print("\nTaranacak yeni gorsel yok.")
        return

    print(f"\n{len(to_scan)} strateji taranacak...\n")

    for i, (sid, img_path) in enumerate(to_scan.items(), 1):
        display = STRATEGY_DISPLAY_NAMES.get(sid, sid)
        print(f"[{i}/{len(to_scan)}] {display} ({img_path.name}) taranıyor...")
        try:
            result = await scan_strategy(client, sid, img_path)
            existing[sid] = result
            print(f"  OK")
        except Exception as e:
            existing[sid] = {"error": str(e), "image_file": img_path.name}
            print(f"  HATA: {e}")

    # Metadata ekle
    existing["_metadata"] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": "grok-4-1-fast-non-reasoning",
        "version": 1,
        "total_strategies": len([k for k in existing if not k.startswith("_")]),
    }

    desc_path.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nKaydedildi: {desc_path}")
    ok = sum(1 for k, v in existing.items() if not k.startswith("_") and not v.get("error"))
    err = sum(1 for k, v in existing.items() if not k.startswith("_") and v.get("error"))
    print(f"Sonuc: {ok} basarili, {err} hatali")


if __name__ == "__main__":
    asyncio.run(main())
