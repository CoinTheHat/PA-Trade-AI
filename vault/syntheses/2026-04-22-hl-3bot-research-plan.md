---
title: Hyperliquid 3-Bot Integration — Research Plan + Lighter Lessons
tags: [synthesis, hyperliquid, planning, lessons-learned, 2026-04]
date: 2026-04-22
status: planning
related:
  - "[[entities/exchanges/hyperliquid]]"
  - "[[entities/exchanges/lighter]]"
  - "[[decisions/2026-04-22-lighter-bbo-fix]]"
  - "[[decisions/2026-04-22-lighter-parity-round2]]"
---

# Hyperliquid 3-Bot Integration — Research + Plan

## Karar (2026-04-22)

Kullanıcı **3-bot paralel test** kararı aldı: Bitget + Lighter + Hyperliquid birlikte çalışacak. Lighter düşük hacimli olduğu için parity'de zayıf → HL daha yüksek likidite ile Bitget'e daha yakın benchmark.

**Süreç:**
1. **Yarın (2026-04-23)** önce 1 saatlik araştırma (kod yazma yok)
2. Research brief'i gözden geçir
3. Kullanıcı onay verirse → adapter implementation
4. **Lighter'ı atmıyoruz** — 1-2 hafta paralel çalıştırıp hangisi parity'de iyi olduğunu görürüz

---

## 🧠 LIGHTER DEN ÖĞRENİLEN DERSLER (HL'de TEKRARLAMAMAK için)

> Bunlar benim 2026-04-18 → 2026-04-22 arasında yaptığım hatalar. HL entegrasyonunda her birini ÖN KONTROL LİSTESİ olarak kullanılacak.

### ⚠️ #0 — HATALARIN EN KRİTİĞİ: `ALL_SCAN_TFS` vs `SCAN_HIERARCHIES` ayrımı

Lighter round 1'de en çok zarar veren silent bug'dı. HL'de AYNI HATAYI YAPARSAM İKİNCİ KEZ 2 GÜN KAYBEDERİM.

**İki ayrı constant var, ikisini de senkron tutmak şart:**

```python
# SCAN_HIERARCHIES — hangi (htf, mtf, ltf) kombinasyonları scan edilir
SCAN_HIERARCHIES = [
    {"htf": "4h",  "mtf": "1h",  "ltf": "15m"},  # scalp
    {"htf": "1d",  "mtf": "4h",  "ltf": "1h"},   # swing
    {"htf": "1w",  "mtf": "1d",  "ltf": "4h"},   # position  ← 1w BURADA
]

# ALL_SCAN_TFS — analysis_loop hangi TF'leri fetch eder
ALL_SCAN_TFS = ["5m", "15m", "1h", "4h", "1d", "1w"]   # ← 1w BURADA DA OLMALI
```

**Silent bug mekanizması**: `SCAN_HIERARCHIES`'ta `1w` var ama `ALL_SCAN_TFS`'te yoksa → analysis_loop 1w data fetch etmez → `scan_pair()` içinde `df_dict.get("1w")` None döner → eski kodda `list(df_dict.values())[0]` fallback (15m data kullanır!) → 1w trend hesapları **tamamen yanlış** → position tier setup'ları hiç üretilmez → bot sessizce çalışmaya devam eder ama swing/position setup **SIFIR**.

**HL için iki kontrol**:
1. `ALL_SCAN_TFS`'te `1w` var mı? (Lighter'da unuttum — 48 saat 0 swing setup)
2. `scan_pair()` silent fallback YOK, strict check VAR mı? (Round 2'de düzelttim)
```python
# HL'de bu kodu ilk başta koy (silent fallback tuzağına düşme!):
_missing = [tf for tf in (htf, mtf, ltf) if tf not in df_dict or df_dict[tf] is None or df_dict[tf].empty]
if _missing:
    logger.warning("scan_pair: %s missing TF data %s", pair, _missing)
    return None
```

**Kanıt**: Bu fix sonrası Lighter'da ilk 1w setup geldi: `SETUP STORED: XAU/USDT short tf=1w/1d/4h conf=86 tier=A` (2026-04-22 15:22 UTC).

---


### 1. ❌ API endpoint'lerini ÖNCE probe et, varsayımla gitme
- **Hata**: `orderBookDetails`'ın bid/ask döndürdüğünü varsaydım, defensive probe yazdım, 4 gün boşa geçti
- **Ders**: HL SDK/REST endpoint'lerini `curl` veya SDK ile DİREKT PROBE et, field'ları gözle doğrula, sonra koda yaz
- **HL için kontrol edilecek**:
  - `info.l2_book(coin)` — gerçek bid/ask döndürüyor mu?
  - `info.all_mids()` — snapshot mark price
  - Candle fetch endpoint: `info.candles_snapshot()` — OHLC data
  - Order submit: `exchange.order()` — limit + trigger (SL/TP)

### 2. ❌ Bir feature'ı Bitget'e ekleyip Lighter'a yansıtmayı UNUTMAK
- **Hata 1**: `_1h_trade_pairs` / `_1h_trade_combos` Bitget'e ekledim, Lighter'a yansıtmadım → 2 gün gecikti
- **Hata 2**: Dust filter (`MIN_POSITION_USDT=5`) Bitget'e ekledim, Lighter'a port etmedim → hâlâ eksik
- **Ders**: **BITGET = REFERENCE**. HL her zaman Bitget'le **feature parity checklist**'le doğrulanacak
- **HL için PARITY CHECKLIST (her feature Bitget'te var → HL'ye port edilmeli)**:
  - [ ] **🔴 `ALL_SCAN_TFS` — `["5m","15m","1h","4h","1d","1w"]` (1w UNUTMAK → 2 gün kayıp; bkz. #0 kritik ders)**
  - [ ] **🔴 `SCAN_HIERARCHIES` — scalp(4h/1h/15m), swing(1d/4h/1h), position(1w/1d/4h) — 1w hierarchy DAHİL**
  - [ ] **🔴 `scan_pair()` strict TF check — silent fallback YOK (bkz. #0 kritik ders)**
  - [ ] `_1h_trade_pairs` — `["CL/USDT"]`
  - [ ] `_1h_trade_combos` — `{"TSLA/USDT":["sweep_mss"], "NVDA/USDT":["ifvg_entry"]}`
  - [ ] `_4h_trade_concepts` — `["fvg_retrace"]`
  - [ ] `_nearmiss_concepts` — `["displacement_ob"]`
  - [ ] `_nearmiss_tiers` — fvg B→NM, ifvg A(trend≥2)/C→NM
  - [ ] `pair_filter.blacklist` — 15 pair (ZEC, ENA, RIVER, MSTR, M, SKYAI, ORDI, PNUT, SHIB, BIO, CRCL, TRUMP, XAUT, XAG, PAXG)
  - [ ] `pair_filter.min_daily_volume_usdt` — 10M (Bitget) vs 20M (Lighter) — HL hangi?
  - [ ] `pair_filter.max_pairs` — 40
  - [ ] `DUPLICATE_MEMORY_HOURS=4`, `ZONE_DEDUP_HOURS=6`, `SL_COOLDOWN_SECONDS=14400`
  - [ ] `filtered_signals` 4h dedup (pair, concept, direction)
  - [ ] `_active_setups` + `_remove_superseded_setups` logic
  - [ ] Dust filter `MIN_POSITION_USDT=5` (duplicate pair check'te)
  - [ ] Tier system — fvg S/A/C live, B NM; ifvg S/A live, A(trend≥2)/C NM
  - [ ] Score threshold 65, RR min 2.0
  - [ ] TP1 cap 0.8R, TP2 cap 2.5R
  - [ ] Max SL% per concept — fvg/ifvg 2%, breaker 3%, sweep 1%
  - [ ] BE SL formula — `entry * 0.9999` (long), `entry * 1.0001` (short) — `0.2R` değil!
  - [ ] Parity logs `_parity_sig()` — HL için `PARITY_LOG_ENABLED=1`
  - [ ] WAF/rate-limit cache (positions 15s cache + retry)

### 3. ❌ Yanlış branch'e push (lighter-integration vs main)
- **Hata**: Lighter repo'yu `lighter-integration` branch'ine 2 kez pushladım, Railway `main`'den deploy ediyordu → değişiklikler canlıya yansımıyordu
- **Ders**: HL repo kurulurken **Railway deploy branch'i NE ise ona push et**. Kurulum sırasında doğrula
- **HL için**: Adapter repo setup'ında ilk commit'te `git remote -v` + `git branch -vv` kontrol

### 4. ❌ .env'de yanlış credential
- **Hata**: Lokalde `TradeAI-lighter/.env` dosyasına yanlışlıkla Bitget DATABASE_URL yazmışım → iki bot aynı DB sanılmıştı
- **Ders**: Her bot .env'sinde `DATABASE_URL` ve diğer credential'lar **ayrı + doğrulanmış** olmalı
- **HL için**: Yeni `TradeAI-hl/.env` oluştur, HL-özgü DATABASE_URL + HL API keys, **başlamadan önce `grep` ile cross-check**

### 5. ❌ API docs okumadan kod yazma
- **Hata**: Lighter SDK'da `best_bid`, `bid_price` gibi field varsayımları yaptım — doc okumadım, SDK repo'yu klonlamadım
- **Ders**: HL docs (`https://hyperliquid.gitbook.io/hyperliquid-docs/`) + SDK README'yi **kod yazmadan önce** baştan sona oku

### 6. ❌ Backtester/live parite iddiaları uydurma
- **Hata**: "Backtester BE offset `entry+0.2R` kullanıyor" dedim — gerçek `0.0R`. Kullanıcı yakaladı
- **Ders**: Kod iddia etmeden önce **dosyayı oku ve göster**. "Sanırım" / "muhtemelen" = Bash+Read ile doğrula.

### 7. ❌ "Kafana göre kod değiştirme" uyarısını unutma
- **Hata**: Kullanıcı manuel WL değiştirdiğinde bilmeden değişiklik yaptım, birkaç kez "siktir et boşver" / "git son commiti çek" duydum
- **Ders**: HER değişiklik öncesi kullanıcıdan ONAY al. Özellikle:
  - Config değişiklikleri
  - Branch operations
  - DB query'leri yazma (okuma OK)
  - Commit + push

### 8. ❌ Parity "round 1 yeter" yanılgısı
- **Hata**: 2026-04-20'de Lighter parity fix yaptım, "tamam" dedim. 2026-04-22'de ChatGPT audit 4 eksik bulgu daha çıkardı
- **Ders**: HL entegrasyonu sonrası **mutlaka file-level parity audit** yap (diff Bitget ↔ HL repo). 1 round yetmez.

### 9. ❌ Vault'a geç dekümantasyon
- **Hata**: Kararlar alındıktan 1-2 gün sonra vault'a yazdım, bazı kararlar hiç yazılmadı
- **Ders**: **Her commit öncesi** ilgili decision/synthesis sayfası yazılacak — CLAUDE.md'de de bu kural var (Kritik Kural #7)

### 10. ❌ TodoWrite kullanmama
- **Hata**: Parity fix round 2'yi 4 fix olarak yaptım ama todo list tutmadım, 1 fix (dust filter port) unuttum
- **Ders**: HL entegrasyonunda **TodoWrite ile checklist** — parity checklist üstünde direkt işaretle

---

## 📋 Yarın Yapılacak Research (2026-04-23, ~1 saat)

### A. Hyperliquid Capability Assessment
1. **SDK ve docs**:
   - `hyperliquid-python-sdk` PyPI → version, API surface
   - https://hyperliquid.gitbook.io/hyperliquid-docs/ — aç, tamamlama oku
   - Örnek: https://github.com/hyperliquid-dex/hyperliquid-python-sdk

2. **Bizim WL 21 pair'inin kaçı HL'de var?**
   - Kontrol et: BTC, ETH, SOL, XRP, TAO, HYPE, DOGE, PEPE, SUI, TSLA, ADA, BNB, LINK, BCH, APT, NVDA, DOT, NEAR, AAVE, AVAX, CL, XAU
   - HL'nin stok/emtia desteği var mı? (TSLA, NVDA, CL, XAU özellikle)

3. **BBO & Ticker data**:
   - `info.l2_book(coin)` → bid/ask native? (✅ Lighter fiyaskosunu tekrarlamamak için ilk kontrol)
   - Mark price + last trade price — ayrı endpoint mi?

4. **Order routing**:
   - Limit order (SL/TP olmadan) + trigger (SL plan) + TP plan — HL native destekliyor mu?
   - Isolated margin support? Leverage değiştirme? Max leverage (20x)?

5. **Position + balance fetch**:
   - `info.user_state(address)` — positions + balance snapshot
   - Rate limit nasıl? (Lighter WAF 405 ile karşılaşmıştık)

6. **Candle fetch**:
   - `info.candles_snapshot(coin, interval, startTime, endTime)` — 1w data gerçekten dönüyor mu?
   - TF support: 1m, 5m, 15m, 1h, 4h, 1d, 1w hepsi var mı?

### B. Integration Complexity Estimate

| Görev | Tahmin |
|-------|-------:|
| `exchange/hyperliquid_exchange.py` yazmak | 4-6 saat |
| Candle fetch + alignment (bar close timing) | 1-2 saat |
| Order routing (entry+SL+TP+BE) | 3-4 saat |
| Position manager adapt | 2-3 saat |
| Config + .env setup | 30dk |
| Railway service + DB | 30dk |
| Parity audit + deploy test | 2-3 saat |
| **Toplam** | **12-18 saat** (~2 gün aktif iş) |

### C. 3-Bot Operasyon Planı

```
┌─────────┐  ┌──────────┐  ┌───────────┐
│ Bitget  │  │ Lighter  │  │ Hyperliq  │
│ REFERENCE│  │ LOW-VOL  │  │ HIGH-VOL  │
└────┬────┘  └────┬─────┘  └─────┬─────┘
     │            │              │
     └────────────┼──────────────┘
                  │
            Shared Vault
            (karar hafızası)
```

- 3 Railway service, 3 DB, 3 repo
- Vault Bitget repo'sunda (mevcut), diğerleri link alır
- 1-2 hafta paralel → parity rate'i en iyi olan asıl testnet, diğer(ler)i izleme modu
- Auto-trade'i sadece Bitget'te aktif başta (R=$20, 20x), diğerleri observation

---

## ⏰ Yarın Yapılacak

1. ☐ Bu araştırmayı yap (~1 saat)
2. ☐ Research brief'i kullanıcıya sun
3. ☐ Kullanıcı onayından SONRA → implementation
4. ☐ Parity checklist'i TodoWrite ile takip et
5. ☐ Her önemli kararı vault'a yaz (commit öncesi)

## Kaynak

- Lighter entegrasyon hikâyesi: [[decisions/2026-04-18-align-lighter-to-bitget]] → [[decisions/2026-04-20-lighter-parity-fixes]] → [[decisions/2026-04-22-lighter-parity-round2]] → [[decisions/2026-04-22-lighter-bbo-fix]]
- ChatGPT audit: [[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]
- Önceki plan dosyası: `C:\Users\atknl\.claude\projects\...\memory\project_hyperliquid_plan.md` (backlog)
