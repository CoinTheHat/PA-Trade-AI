# TradeAI Vault — Schema & Rules

Bu dosya vault'un schema'sıdır. Claude Code bu dosyayı okuyup vault'u bu kurallara göre yönetir.

---

## Proje Kimliği

- **Proje**: TradeAI — ICT/SMC Trading Bot (Python, asyncio, PostgreSQL)
- **Üç bot** (3-bot mimarisi, 2026-04-27 itibariyle):
  - **Bitget bot** (reference, CEX): `C:\Users\atknl\Desktop\TradeAI\`, repo `PA-Trade-AI`, branch `master`. Vault burada.
  - **Lighter bot** (derivative, DEX): `C:\Users\atknl\Desktop\TradeAI-lighter\`, repo `Pa-Lighter`, branch `main` (Railway deploy) + `lighter-integration` (dev, main'e ff-only)
  - **Hyperliquid bot** (derivative, L1 DEX): `C:\Users\atknl\Desktop\TradeAI-hl\`, repo `Hl_Trade`, branch `main` (Railway deploy) + `hl-integration` (dev, main'e ff-only). 18 kripto pair, observation mode.
- **Deploy**: Railway (üç bot ayrı service + ayrı PostgreSQL DB). `git push` autodeploy tetikler.
- **Vault konumu**: Bitget repo içinde (`TradeAI/vault/`) — üç bot ortak karar hafızası.

## Dil Kuralı

- **Konuşma/açıklama/özet**: Türkçe
- **Kod, teknik terim, dosya adı, klasör adı, API alanı**: English
- Karma cümle OK: "fvg_retrace score threshold 70→65'e düştü çünkü backtest daha fazla valid setup göstermiş"
- Wiki link'leri: `[[concepts/fvg_retrace]]` — dosya adı daima lowercase_snake

## Klasör Yapısı

```
vault/
├── CLAUDE.md          # bu dosya — schema + embedded prompts
├── index.md           # içerik kataloğu (hub)
├── log.md             # timestamped event log
├── raw/               # IMMUTABLE: sadece oku, asla yazma
│   ├── live-reports/  # haftalık/aylık PnL raporları (dump)
│   ├── conversations/ # önemli Claude sohbet özetleri
│   └── parity-logs/   # Bitget vs Lighter diff dumpları
├── sources/           # raw'dan özet sayfalar (YAML + H1 + bölümler)
├── entities/
│   ├── exchanges/     # Bitget, Lighter, Hyperliquid, vs
│   ├── pairs/         # BTC, ETH, TAO, PEPE, vs — per-pair perf & notlar
│   └── files/         # pa_engine, market_scanner, algola_entries, vs
├── concepts/          # soyut kavramlar (fvg_retrace, tier_system, r_based_sizing, vs)
├── decisions/         # atomic kararlar (tek karar = tek sayfa, YYYY-MM-DD prefix)
├── syntheses/         # QUERY cevaplarından doğan karşılaştırma/analiz
└── lint-report.md     # LINT çıktısı (otomatik yenilenir)
```

## Sayfa Format Kuralı

Her sayfa YAML frontmatter ile başlar:

```yaml
---
title: <İnsan okunur başlık>
tags: [concept, active]          # ya da [decision, 2026-04], [entity, exchange]
date: 2026-04-18
status: active                   # active | deprecated | archived
related: [[concepts/fvg_retrace]], [[decisions/2025-XX-score-threshold-65]]
source: raw/live-reports/2026-04-weekly.md   # varsa
---

# H1 Başlık

İçerik...
```

## Kritik Kurallar

1. **Raw immutable**: `raw/` altına Claude ASLA yazmaz. Kullanıcı manuel koyar.
2. **Sourcing zorunlu**: Her önemli iddia bir kaynağa (`raw/...` veya `sources/...`) bağlı olmalı. Kaynağı belirsiz iddia → `{TODO: kaynak doğrula}`.
3. **Atomic decision**: Bir decision sayfası tek karar içerir. Birden fazla karar → ayrı sayfalar.
4. **Çelişki silme, işaretle**: Eski karar yeni kararla çakışıyorsa eski sayfa `status: deprecated` yap, üstüne `> DEPRECATED by [[decisions/YYYY-MM-DD-...]]` banner'ı ekle. Silme.
5. **Çift yönlü link**: A → B linklerken B'nin `related` listesine de A eklenmeli.
6. **PnL R cinsinden**: SL=-1R, BE=0.27R, TP1=0.8R cap, TP2=2.5R cap. Yüzde yazma, R yaz.
7. **Deploy-affecting decision = mutlaka sayfa**: Score threshold, concept aç/kapa, tier değişimi, fee/risk parametre değişimi → daima `decisions/` sayfası.

## INGEST Workflow

Kullanıcı `raw/` altına yeni dosya koyduğunda veya "şunu ingest et" dediğinde:

1. En son değiştirilen raw dosyasını oku (veya kullanıcının işaret ettiği)
2. Çıkar: ana konu, anahtar bulgular, bahsedilen entity'ler, kavramlar, kararlar, sorunlar
3. Kullanıcıya 5 maddeli özet ver, **yazmadan önce onay iste**
4. Onay sonrası:
   - `sources/<kategori>/<YYYY-MM-DD>-<slug>.md` yaz
   - Her entity/concept/decision için `entities/`, `concepts/`, `decisions/` altında sayfa oluştur/güncelle
   - Çift yönlü link'le
   - `index.md` ilgili bölümü güncelle
   - `log.md` girişi ekle: `## [YYYY-MM-DD] ingest | <slug>` + dokunulan dosyalar
5. Özet: kaç sayfa oluşturuldu/güncellendi, kaç cross-reference

## QUERY Workflow

Kullanıcı wiki'ye soru sorduğunda:

1. `index.md` oku → ilgili kategorileri belirle
2. İlgili sayfaları oku (sources/, entities/, concepts/, decisions/, syntheses/)
3. Cevabı sentezle — her iddia için kaynak referansı ver
4. Karşılaştırma/analiz/yeni sentez ise **sadece chat'te bırakma** → `syntheses/` altında yeni sayfa yaz
5. Wiki'de cevap yoksa → hangi bilgi eksik, hangi raw ingest edilmeli, söyle
6. `log.md`'ye `## [YYYY-MM-DD] query | <özet>` ekle
7. Cevabı ve yeni/güncellenen sayfa listesini ver

## LINT Workflow

Kullanıcı "lint" derse:

`raw/` HARİÇ tüm .md dosyalarını tara. Ara:
1. **Çelişki**: iki sayfa aynı konuda zıt iddia
2. **Eskimiş iddia**: son 30 günde raw'a girenler mevcut sayfaları geçersiz kılmış mı
3. **Yetim sayfa**: hiçbir yerden `[[link]]` almayan sayfa
4. **Eksik kavram**: ≥3 sayfada geçen ama kendi sayfası olmayan kavram
5. **Tek yönlü xref**: A→B var ama B'nin `related`'ı A'yı saymıyor
6. **Zayıf kaynak**: önemli sayfa ama tek raw kaynağa dayanıyor

Bulguları `lint-report.md`'ye yaz. **OTOMATIK DÜZELTME YAPMA** — sadece raporla. Her bulgu için: kategori, etkilenen dosya, somut öneri, öncelik (H/M/L).

Sonunda `log.md`'ye `## [YYYY-MM-DD] lint | N bulgu (H:x M:y L:z)` ekle.

---

## Proje-Spesifik Bilgi (Claude için)

### Aktif Konseptler (2026-04-18)
- `fvg_retrace` (base score 68)
- `ifvg_entry` (base score 75, depth 0.85)
- `breaker_block` (base score 70)
- `sweep_mss` (base score 72)
- `displacement_ob` → **near-miss only** (`_nearmiss_concepts`)

### Filtreler
- Score threshold: **65** (was 70)
- Min RR: **2.0**
- TP1 cap: **0.8R**, TP2 cap: **2.5R**
- Max SL%: ifvg/fvg %2, breaker %3, sweep %1, min %0.5
- Fee: maker %0.02/side, round-trip %0.04 → ~0.053R/trade

### Tier System
- **S**: trend=0, !ranging
- **A**: trend≥2
- **B**: trend=1
- **C**: ranging
- `fvg_retrace`: S/A/C kalıyor, B → near-miss
- `ifvg_entry`: S/A kalıyor, eski A(trend≥2)/C(ranging) → near-miss

### Auto-Trade (LIVE)
- R=$10, leverage=20x, isolated, max 10 concurrent
- Max notional $2000, max margin $200
- Entry: limit order (SL/TP'siz) → plan order'lar ayrı
- TP akışı: Entry → SL plan + TP1 plan → TP1 fill → cancel SL → BE SL + TP2 plan
- CCXT routing: `stopLossPrice`/`takeProfitPrice`

### User Preferences (yaz bunları sayfa yazarken hatırla)
- **Fikir alma**: Değişiklik yapmadan önce sor, "kafana göre düzeltme yapma"
- **Backtest**: Kullanıcı çalıştırır (Hetzner), sen çalıştırma
- **Near-miss ≠ signal**: Karıştırma, ayrı DB tablosu (`filtered_signals`)
- **Bitget reference**: Bitget çalışıyor, Lighter ona benzetilir

---

## Embedded Prompts (kısa versiyonlar)

### Manuel INGEST tetikleme
```
HEDEF: C:\Users\atknl\Desktop\TradeAI\vault

raw/<kategori>/ altına yeni dosya ekledim. CLAUDE.md'deki INGEST Workflow'u uygula.
(Dil: TR)
```

### Manuel QUERY tetikleme
```
HEDEF: C:\Users\atknl\Desktop\TradeAI\vault

Wiki'ye şu soruyu sor: <SORU>

CLAUDE.md'deki QUERY Workflow'u uygula. (Dil: TR)
```

### Manuel LINT tetikleme
```
HEDEF: C:\Users\atknl\Desktop\TradeAI\vault

CLAUDE.md'deki LINT Workflow'u uygula. lint-report.md yaz, düzeltme yapma.
Eşikler: ESKI_ESIK_GUN=30, MIN_BAHIS_SAYISI=3. (Dil: TR)
```
