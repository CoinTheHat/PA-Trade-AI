---
title: Monday Range + CISD — Near-miss Integration Plan (pending)
tags: [decision, plan, pending, monday-range, cisd, 2026-04]
date: 2026-04-22
status: pending
related:
  - "[[concepts/monday_range_cisd]]"
  - "[[decisions/2026-04-22-monday-range-cisd-rejected]]"
  - "[[syntheses/2026-04-22-monday-range-cisd-research]]"
---

# Monday Range + CISD — Near-miss Integration Plan

## Karar

Concept'i **near-miss only** olarak iki bota (Bitget + Lighter) entegre edeceğiz. **Filter yok, metadata tagging var**. Canlıda data biriktikten sonra hangi alt-variant kârlı, hangisi değil görüp ona göre decision'a çevireceğiz.

## Neden "Filter YOK, Tagging VAR"

Kullanıcının dikkat çektiği kritik nokta:

> "Offset 1 de açık olsun sadece etiket olsun taraftarıyım. Disp OB backtest'te iyiyken live'da sıçtı mesela."

### Displacement OB Dersi
- 2025'te backtest'te pozitif görünen `displacement_ob` concept'i canlıda **avg_r = -0.271R** (306 closed sample) ile zayıfladı
- Near-miss'te 10 TP2 sadece / %3.3 TP2 rate
- Eğer backtest'te "iyi" gözlemi üzerine filter'larla kısıtlayıp canlıya alsaydık, canlıda geçerli sample yetersiz olurdu

### Öğrenilmiş ders
Backtest 51 hafta küçük sample. "Offset=2 100% WR" gibi sinyaller overfit olabilir. **Canlıda paralel tüm varyantları ölçmek** (offset 1/2/3, pullback yes/no, trend bias yes/no) tek güvenli yol.

## Backtest Özeti (Canlıya Girmeden ÖNCE Bilinenler)

Script: `scripts/bt_monday_range_cisd.py` (with debug fields), runner: `scripts/bt_monday_cisd_grid_hetzner.sh`.

### Robust Config (BTC + ETH ikisinde de pozitif)
```
cisd_window=2, sl_buffer=0.3%, max_tp_r=1.5R, trend_filter=True, tuesday_only=False
```

| Pair | Trades/yr | WR | Avg R | Total R/yr | Max DD |
|------|----------:|:--:|:-----:|:----------:|:------:|
| BTC | 31 | 58.1% | +0.38R | +11.71R | 4.23R |
| ETH | 33 | 48.5% | +0.21R | +6.98R | 4.18R |
| **Toplam** | **64** | — | — | **+18.69R** | — |

### Backtest'te Bulunan Patternler (canlıda TEYİT gerekli)
1. **CISD offset=2 her iki pair'de %80-100 WR** — ama subset self-selection olabilir, canlıda kanıtlanmalı
2. **Short > Long** (BTC short 66.7% / long 50%; ETH short 57.1% / long 42.1%)
3. **Sweep depth ≥ 0.1%** winner'larda 2x daha deep
4. **Wednesday negatif** BTC'de (3 trade / 0% WR) — küçük sample, yanıltıcı olabilir
5. **Bearish trend alignment** daha güçlü

### Red Flag
- 51 haftalık sample küçük, istatistiksel gürültü yüksek
- Twitter'ın %80 WR iddiası backtest'te bile kanıtlanmadı (en iyi mekanik config %65)
- Discretionary ICT trader'ların avantajı mekanize edilemez

## Implementation Planı (Pending — Approval Bekliyor)

### A. Yeni Matcher — `MondayRangeCisdMatcher`
**Dosya**: `strategies/algola_entries.py` (~200 satır yeni kod)

**Girdi**: 1D TF (Monday H/L hesabı), 15m TF (sweep + CISD detection)

**Mantığı**:
1. Haftalık Pazartesi H/L cache'le (UTC 00:00-00:00)
2. M15 bar'ı geldiğinde:
   - Sweep kontrolü: `low < MonL AND close > MonL` (long) veya tersi
   - CISD kontrolü: sonraki 1-3 bar içinde opposite-body close
3. Match → Signal üret + metadata doldur

### B. Metadata Tagging (Kritik — FILTER YOK)

Her sinyal `filtered_signals.metadata` JSONB'ye şu alanları yazar:

```json
{
  "concept_variant": "monday_range_cisd",
  "cisd_bar_offset": 1,                    // 1/2/3 — slicing için
  "sweep_depth_pct": 0.15,                 // wick derinliği
  "monday_range_pct": 3.42,                // range width
  "pullback_confirmed": true,              // bar 1 CISD yönünde değil
  "trend_bias": 1,                         // 1/0/-1 (bull/neutral/bear)
  "entry_from_opp_pct": 2.8,               // TP'ye olan mesafe
  "entry_hour_utc": 14,
  "entry_dow": 1,                          // Mon=0, Tue=1
  "sweep_bar_body": "bullish"              // sweep bar'ın kendi rengi
}
```

Canlıda 30+ sample birikince `filtered_signals.metadata->>alan` ile SQL slicing → hangi kombinasyon kârlı net görülür.

### C. Scan Mekaniği
- **Pair whitelist**: BTC/USDT + ETH/USDT sadece (config `_mondayrange_pairs`)
- **LTF**: 15m
- **Monday H/L cache**: week-key ile (hafta başlangıcı UTC 00:00 Mon)
- **Dedup**: mevcut 4h dedup yeterli (aynı concept+pair+direction 4h'de max 1)

### D. Near-miss Routing
- `config/config.json`:
  - `_nearmiss_concepts` listesine `"monday_range_cisd"` ekle
  - `_mondayrange_pairs: ["BTC/USDT", "ETH/USDT"]` yeni key
- Bu concept ASLA live trade olmaz → sadece `filtered_signals` tablosuna düşer
- Outcome tracking otomatik (mevcut `signal_tracker` 4h sonra TP/SL/BE'e göre kapatır)

### E. Default Parametreler (backtest optimize DEĞİL)
| Parametre | Değer | Not |
|-----------|:-----:|-----|
| SL buffer | 0.3% | backtest robust config |
| TP | opposite range side | 2.5R cap (live standard) |
| Min SL | 0.5% | standard |
| Max SL | 2% | standard |
| Base score | 72 | sweep_mss ile aynı |
| Tier | S/A/B/C | standard |
| CISD window | 3 bar | offset 1-3 hepsi kaydedilir (etiketle) |

**Önemli**: `min_cisd_offset`, `require_pullback` gibi filter'lar **UYGULANMAYACAK** — hepsi metadata'da tagged olarak geçecek. Canlıda slice analiziyle karar verilecek.

### F. Nerelere Dokunulacak

**Bitget repo** (`TradeAI/`):
| Dosya | Değişiklik |
|-------|-----------|
| `strategies/algola_entries.py` | `MondayRangeCisdMatcher` class (~200 satır) |
| `core/pa_engine.py` | concept registry + base score 72 |
| `scanner/market_scanner.py` | 15m scan döngüsünde BTC/ETH için matcher çağrısı |
| `config/config.json` | `_nearmiss_concepts` + `_mondayrange_pairs` |

**Lighter repo** (`TradeAI-lighter/`):
- Aynı 4 dosya, port edilir (CLAUDE.md'deki Lighter parity checklist ile cross-check)

### G. Tahmini Süre
- Bitget implementation: ~3-4 saat
- Lighter port: ~1 saat
- Test + deploy: 1 saat
- Vault dokümantasyon: 30dk
- **Toplam**: yarım gün

## Canlıdaki Değerlendirme Protokolü

### Birinci aşama (2-4 hafta sonra)
30+ sample birikince SQL slicing:
```sql
-- Hangi offset canlıda en kârlı?
SELECT
  metadata->>'cisd_bar_offset' AS offset,
  COUNT(*) AS n,
  AVG(pnl_pct) AS avg_r,
  COUNT(*) FILTER (WHERE outcome='tp2_hit')::float / COUNT(*) AS wr
FROM filtered_signals
WHERE concept='monday_range_cisd' AND outcome IS NOT NULL
GROUP BY offset;
```

Benzer query'ler: `pullback_confirmed`, `trend_bias`, `entry_dow`, `sweep_bar_body` için.

### Karar Kriterleri
- **Promote (live concept)**: en iyi variant WR ≥ %55, avg_r ≥ +0.25R, sample ≥ 30
- **Keep as near-miss**: marjinal pozitif ama sample yetersiz
- **Abandon**: tüm variant'lar negatif veya avg_r < 0

## İlk Commit Planı (henüz YAPMA)

1. `strategies/algola_entries.py` — matcher class
2. `core/pa_engine.py` — registry
3. `scanner/market_scanner.py` — BTC/ETH 15m path
4. `config/config.json` — near-miss + pair whitelist
5. Local smoke test (data/BTC_USDT_1m_365d.csv 1 hafta segment)
6. Commit: `feat: monday_range_cisd concept (near-miss only, BTC+ETH)`
7. Bitget push → Railway autodeploy
8. Verify canlı: log'da `monday_range_cisd` scan + filtered_signals insert
9. Lighter port + test + push
10. Vault: bu sayfayı `status: active` güncelle + commit SHA

## Sorular (tekrarlama için not)

1. ✅ Concept adı: `monday_range_cisd`
2. ✅ Pair: BTC + ETH sadece
3. ✅ Near-miss only başlangıç
4. ✅ Filter YOK, metadata tagging VAR
5. ⏸ TP cap: 2.5R (live default) vs 1.5R (backtest optimal) — **2.5R öneriliyor**, live data topla
6. ⏸ Base score: 72 vs 65 — **72 öneriliyor**, diğer concept'lerle consistency
7. ⏸ Commit stratejisi: önce Bitget çalışır sonra Lighter — **OK**
8. ⏸ Ne zaman? → **beklemede, kullanıcı "başla" diyince**

## Kaynak

- Backtest script: `scripts/bt_monday_range_cisd.py`
- Analyzer: `scripts/bt_monday_cisd_analyze.py`
- Grid runner: `scripts/bt_monday_cisd_grid_hetzner.sh`
- Grid CSV'ler: `logs/bt_monday_cisd_{btc,eth}_grid.csv` (432 config × 2 pair)
- Debug CSV'ler: `logs/bt_monday_cisd_{btc,eth}_2w_trades.csv` (31 column debug)
- Twitter origin tweet: kullanıcı paylaştı 2026-04-22
- ICT research: [[syntheses/2026-04-22-monday-range-cisd-research]]
- Concept page: [[concepts/monday_range_cisd]]
