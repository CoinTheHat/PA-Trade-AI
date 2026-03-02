"""
Strateji Görsel Referans Tarayıcı
==================================
Her strateji için referans grafik görsellerini alır, Grok vision ile analiz eder
ve sonuçları config/strategy_descriptions.json dosyasına kaydeder.

Multi-image desteği: Her konsept için LONG, SHORT ve EDU görselleri ayrı ayrı
analiz edilir ve birleşik sonuç üretilir.

Kullanım:
    python ai/strategy_vision_scanner.py          # Yalnızca yeni görselleri tara
    python ai/strategy_vision_scanner.py --force  # Hepsini yeniden tara

Görsel isimlendirme kuralı:
    config/strategy_images/{strategy_id}.png            # Tek görsel (eski format)
    config/strategy_images/{strategy_id}_long.png       # LONG setup
    config/strategy_images/{strategy_id}_short.png      # SHORT setup
    config/strategy_images/{strategy_id}_edu.png        # Eğitim/konu anlatım
    config/strategy_images/{strategy_id}_edu2.png       # Ek eğitim görseli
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
    "ftr_continuation",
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
    "ftr_continuation": "FTR (Failure to Return) Continuation",
    "pa_qml":           "Quasimodo (QML) Structure",
}

# ── Görsel suffix'leri ────────────────────────────────────────────────────────

IMAGE_SUFFIXES = ["", "_long", "_short", "_edu", "_edu2"]

# ── Vision prompt şablonları ──────────────────────────────────────────────────

_PROMPT_BASE = """\
Sen uzman bir ICT/SMC (Inner Circle Trader / Smart Money Concepts) teknik \
analisti ve eğitimcisin.

{context}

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

VISION_PROMPT = _PROMPT_BASE.replace(
    "{context}",
    'Sana "{strategy_name}" stratejisinin referans grafik görselini gönderiyorum.',
)

VISION_PROMPT_LONG = _PROMPT_BASE.replace(
    "{context}",
    'Sana "{strategy_name}" stratejisinin LONG (ALIŞ) setup referans görselini gönderiyorum. '
    "Bu görsel bir LONG pozisyon açmak için ideal koşulları gösteriyor. "
    "Özellikle LONG giriş açısından analiz et: giriş noktası, mumların dizilimi, destek bölgesi, "
    "momentum yönü ve dönüş sinyalleri.",
)

VISION_PROMPT_SHORT = _PROMPT_BASE.replace(
    "{context}",
    'Sana "{strategy_name}" stratejisinin SHORT (SATIŞ) setup referans görselini gönderiyorum. '
    "Bu görsel bir SHORT pozisyon açmak için ideal koşulları gösteriyor. "
    "Özellikle SHORT giriş açısından analiz et: giriş noktası, mumların dizilimi, direnç bölgesi, "
    "momentum yönü ve kırılma sinyalleri.",
)

VISION_PROMPT_EDU = _PROMPT_BASE.replace(
    "{context}",
    'Sana "{strategy_name}" stratejisinin eğitim/konu anlatım görselini gönderiyorum. '
    "Bu görsel konseptin teorik yapısını, adımlarını ve kurallarını gösteriyor. "
    "Özellikle konseptin temel kurallarını, adımlarını, dikkat edilecek noktaları ve "
    "kalite unsurlarını çıkar.",
)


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


def _find_images(images_dir: Path) -> dict[str, list[Path]]:
    """Mevcut strateji görsellerini bul. {strategy_id: [Path, ...]} döndürür."""
    found: dict[str, list[Path]] = {}
    for sid in STRATEGY_IDS:
        imgs = []
        for suffix in IMAGE_SUFFIXES:
            for ext in (".png", ".jpg", ".jpeg"):
                img = images_dir / f"{sid}{suffix}{ext}"
                if img.exists():
                    imgs.append(img)
        if imgs:
            found[sid] = imgs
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


def _get_image_suffix(img_path: Path, sid: str) -> str:
    """Görsel dosyasının suffix'ini döndür: '_long', '_short', '_edu', '_edu2', veya ''."""
    stem = img_path.stem
    if stem == sid:
        return ""
    return stem[len(sid):]


def _get_prompt_for_suffix(suffix: str, sid: str) -> str:
    """Suffix'e göre uygun vision prompt'u döndür."""
    name = STRATEGY_DISPLAY_NAMES.get(sid, sid)
    if suffix == "_long":
        return VISION_PROMPT_LONG.format(strategy_name=name, strategy_id=sid)
    elif suffix == "_short":
        return VISION_PROMPT_SHORT.format(strategy_name=name, strategy_id=sid)
    elif suffix.startswith("_edu"):
        return VISION_PROMPT_EDU.format(strategy_name=name, strategy_id=sid)
    return VISION_PROMPT.format(strategy_name=name, strategy_id=sid)


# ── Ana tarama fonksiyonu ───────────────────────────────────────────────────

async def scan_strategy_images(client, strategy_id: str, image_paths: list[Path]) -> dict:
    """Bir konseptin tüm görsellerini tara ve birleşik sonuç üret."""
    result: dict = {}

    for img_path in image_paths:
        suffix = _get_image_suffix(img_path, strategy_id)
        prompt = _get_prompt_for_suffix(suffix, strategy_id)
        b64, media_type = _encode_image(img_path)
        text = await client.generate_with_image(prompt, b64, image_media_type=media_type)
        data = _parse_json_response(text)

        if suffix == "_long":
            result["long_setup"] = data
        elif suffix == "_short":
            result["short_setup"] = data
        elif suffix.startswith("_edu"):
            result.setdefault("educational", []).append(data)
        else:
            # Eski format uyumluluk: tek dosyalı konseptler
            result["general"] = data
            for k in ("visual_description", "key_visual_elements",
                       "pattern_quality_markers", "what_to_avoid"):
                if k in data:
                    result[k] = data[k]

    result["image_files"] = [p.name for p in image_paths]
    result["scanned_at"] = datetime.now(timezone.utc).isoformat()
    return result


# ── Giriş noktası ───────────────────────────────────────────────────────────

async def main():
    root = Path(__file__).parent.parent

    cfg = _load_config(root)
    grok_key = cfg["ai"]["grok_api_key"]

    # GrokProvider'ı import et (proje modülü)
    sys.path.insert(0, str(root))
    from ai.llm_provider import GrokProvider

    client = GrokProvider(api_key=grok_key)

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
        print(f"  Ornek: sweep_fvg_long.png, sweep_fvg_short.png, po3_crypto_edu.png ...")
        return

    # --force yoksa zaten taranmış olanları atla
    force = "--force" in sys.argv
    to_scan: dict[str, list[Path]] = {}
    skipped = []
    for sid, img_paths in discovered.items():
        already_done = sid in existing and not existing.get(sid, {}).get("error")
        if force or not already_done:
            to_scan[sid] = img_paths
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

    total_images = sum(len(paths) for paths in to_scan.values())
    print(f"\n{len(to_scan)} strateji, {total_images} gorsel taranacak...\n")

    for i, (sid, img_paths) in enumerate(to_scan.items(), 1):
        display = STRATEGY_DISPLAY_NAMES.get(sid, sid)
        files = ", ".join(p.name for p in img_paths)
        print(f"[{i}/{len(to_scan)}] {display} ({len(img_paths)} gorsel: {files})")
        try:
            result = await scan_strategy_images(client, sid, img_paths)
            existing[sid] = result
            print(f"  OK")
        except Exception as e:
            existing[sid] = {"error": str(e), "image_files": [p.name for p in img_paths]}
            print(f"  HATA: {e}")

    # Metadata ekle
    existing["_metadata"] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": "grok-4-1-fast-non-reasoning",
        "version": 2,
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
