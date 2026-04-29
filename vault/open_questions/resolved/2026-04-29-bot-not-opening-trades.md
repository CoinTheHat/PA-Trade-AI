# Bot Trade Açmıyor — 24+ Saat 0 Tracked Signal

**Tarih:** 2026-04-29
**Status:** ✅ RESOLVED 2026-04-30 — kod hatası DEĞİL, market koşulu
**Priority:** HIGH (live auto-trade etkisi)

## ⚡ Özet Çözüm (2026-04-30)

**Tanı:** Bear market + düşük volatilite kombinasyonu. PA Engine, zone matcher'lar ve filter chain doğru çalışıyor — aktif setup yok.

**Bulgular:**
- Zone collection sağlam (50-70 zone/pair, 8 FVG her birinde)
- Reject sebepleri: `stale=7-8/12` (FVG'ler 15+ saat eski), `far=2-5/12` (fiyat zone'lardan uzak), `no_sweep=4/4` (son 80 mum sweep yok)
- AVAX gibi nadir setup'lar `R010 (SL_MIN_DISTANCE)` sessiz reject'ine takılıyordu — DEBUG log INFO'ya çıkartıldı (`f242291`)
- 23 Nisan'da regime shift: önceki 7g near-miss -80R → sonraki 7g +57R

**Yapılan iyileştirmeler:**
- 4 matcher'a reject counter (commit `e0afd7f`)
- `_4h_trade_combos` pair-specific yapı + 3 yeni combo (commit `7ef51b1`): ADA-sweep, SUI-breaker, LINK-4h-breaker
- `validate_signal` reject log INFO + `counter_trend_reject` breakdown bug fix (commit `f242291`)
- Log spam optimizasyonu (commit `5a96d1d`)

**Detay:** [[../decisions/2026-04-30-1h-4h-combo-expansion-v2]] + [[../log#2026-04-30]]

⏳ **2026-05-07 follow-up**: ADA + SUI + LINK combo outcome DB kontrolü.

---

## Özet

24+ saattir bot hiç trade açmıyor. `tracked_signals` tablosu 24 saatlik pencerede boş.
Live cycle log'larında valid signal'ler PA Engine'den çıkıyor (score ≥ 65, RR ≥ 2.0)
ama `tracked_signals`'a yazılmıyor. **Silent reject** var, sebebi belirsiz.

## Belirtiler

- Cycle 212-216 boyunca "0 setups stored" mesajları
- PA Engine'de valid signal çıkıyor (loglara göre)
- Ne Telegram'a sinyal gidiyor, ne tracked_signals'a kayıt
- near-miss tablosu çalışıyor (filtered_signals dolu)
- Auto-trade 0 trade açtı

## Şimdiye Kadar Eldenen Hipotezler (Hepsi Yanlış Çıktı)

### 1. Duplicate filter near-miss'i sayıyor mu?
**User sorusu:** "near missesdaki işlemlerin debup ile sinyalleri aynı mı sayıyor"
**Cevap:** HAYIR. `_last_signal_levels` ve `signal_tracker._is_duplicate` sadece `tracked_signals` tablosunu okuyor. Near-miss saymıyor.
**Doğrulandı:** Kod incelemesi.

### 2. AI "no setup" diyor mu?
**User sorusu:** "ai bizde pozlara karar vermiyor ki?"
**Cevap:** HAKLI. AI commentary_only modda çalışıyor, pozisyon kararı vermiyor.
**Yanlış adlandırma:** `_no_setup_cooldowns` ismi yanıltıcı — gerçekte **PA Engine None döndüğünde** set ediliyor. Comment "AI said no setup" yanıltıcı.

### 3. 4h trade'leri kabul etmiyor mu?
**User sorusu:** "4h işlemlerini kabul etmiyor muyuz la"
**Cevap:** Sadece `fvg_retrace` 4h açık (`_4h_trade_concepts`). Diğerleri near-miss only.

## Eldenen Trace Loglar (commit de931c6)

`scanner/market_scanner.py` içine 3 INFO seviye trace eklendi:

```python
# TRACE 1: NO_SETUP_COOLDOWN aktif (yani önceki cycle scan_pair None döndü)
logger.info("TRACE_NO_SETUP_COOLDOWN: %s %s skipped (%ds remaining)", ...)

# TRACE 2: scan_pair bu cycle'da None döndü
logger.info("TRACE_SCAN_NONE: %s %s/%s/%s scan_pair returned None", ...)

# TRACE 3: scan_pair valid signal döndü — buradan sonrası kritik
logger.info("TRACE_SIGNAL_RETURNED: %s %s/%s/%s concept=%s dir=%s score=%d rr=%.2f", ...)
```

**Beklenen:** Railway autodeploy bittikten sonra log'larda hangi trace'in baskın olduğunu göreceğiz.

## Olası Sebepler (Henüz Test Edilmedi)

### A. Post-filters silent reject
`market_scanner.py` `_post_filters` içinde:
- SR proximity filter (DISABLED)
- Chase entry filter (DISABLED)
- MTF trend filter (DISABLED)

CLAUDE.md'ye göre hepsi disabled ama kodda ne durumda? **Doğrulanmalı.**

### B. `_used_zones` zone fingerprint dedup (6h)
Zone bazlı dedup. Bir zone'dan aynı yönde 6h içinde sinyal varsa skip.
**Ama:** Bu zaten near-miss'e düşüyor olmalı, tamamen silent reject olmamalı.

### C. `_last_signal_levels` 4-6h memory
Aynı entry seviyesinden 4-6h içinde tekrar sinyal varsa skip.
Bu da silent yapıyor olabilir. **Log eklenmemiş.**

### D. `signal_tracker._is_duplicate` 30 min
30 dakika içinde aynı pair/direction varsa skip. Ama 24+ saattir hiç trade yok!
Tracked boşsa duplicate de bulamaz. **Eleminé.**

### E. WL filter
`_is_wl_pair` kontrolü. Non-WL → near-miss.
Ama tüm WL pair'ler de mi sinyal veremiyor? Bu mümkün değil.

### F. Auto-trade gating (R10, max 10 pos)
`auto_trade.enabled = true` ama belki bir bayrak `False` olmuş olabilir.
**Doğrulanmalı:** Live config dump.

### G. Order manager / approval flow
Signal generated → approval_handler → execute. Bu pipeline'da bir noktada
hata yutuluyor olabilir. `approval_handler` exception'ı log'la mı?

### H. `tracked_signals` insert'i bir yerde fail ediyor
DB write'ı silent fail. Tracked'a kayıt olmadan auto-trade ilerliyor mu?

## Aksiyon Maddeleri (Yeni Session)

1. **Railway log'larını al** — TRACE_* mesajlarından hangisi yoğun?
2. **scan_pair return None yerlerine ekstra log** ekle:
   - `market_scanner.py:1185` (stop_dist hesaplanamadı)
   - `market_scanner.py:1202` (best_match yok / score < threshold)
   - PA Engine içindeki tüm None return path'leri
3. **`_last_signal_levels` skip'ine log** ekle (silent reject şüphesi)
4. **`_used_zones` skip'ine log** ekle
5. **Post-filters'ın gerçekten disabled olduğunu doğrula** (config + kod)
6. **Approval flow exception trap** — herhangi bir adımda yutulan exception var mı?
7. **DB `tracked_signals` insert** — write'ı log'la
8. **Comment fix:** `_no_setup_cooldowns` ile ilgili "AI said no setup" → "PA Engine returned None"

## İlgili Dosyalar

- `scanner/market_scanner.py` (ana döngü, post-filters, dedup)
- `core/pa_engine.py` (scoring, hard reject)
- `dashboard/signal_tracker.py` (`_is_duplicate`, DB write)
- `notifications/approval_handler.py` (signal → execute pipeline)
- `execution/order_manager.py` (auto-trade execution)

## İlgili Commit'ler

- `de931c6` — TRACE_NO_SETUP_COOLDOWN/SCAN_NONE/SIGNAL_RETURNED logs added
- `886bd3f` — approval_handler.py register_trade tp_mid/tp_final fix (3-TP critical bug)
- `591b97e` — _filter_with_caps near-miss 3-TP support
- `108e714` — 3-TP system core
- `b0f8c93` — TP_mid race guard + 0.999 safety shave

## Son User Yorumu

> "vaulta bu durumu yaz yeni session açıcam sebebini araştıralım"

Yeni session'da: bu doküman + Railway log dump ile başlanacak.

## Notlar

- 3-TP sistemi tamamlandı ama **canlı 1 trade bile test edilmedi** — bot trade açmadığı için
- 4h fvg_retrace aktif, sadece 4 sample (+4.40R)
- LINK 4h breaker_block short → 7/7 TP2, +13.51R (potansiyel ekleme, kullanıcı onayı bekliyor)
- TR cooldown'lar son 24h baskınsa, sebep PA Engine'de daha derin
