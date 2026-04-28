---
title: Plan B — 8 Combo Expansion (Bitget config-only)
tags: [decision, combo, expansion, planned, 2026-04]
date: 2026-04-28
status: planned
related:
  - "[[decisions/2026-04-27-hl-integration]]"
  - "[[entities/exchanges/bitget]]"
  - "[[concepts/sweep_mss]]"
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/breaker_block]]"
---

# Plan B — Combo Expansion (Bitget Auto-Trade)

## Karar

Bitget bot'a **8 combo eklemesi** yapılacak (config-only, %0 kod risk). Tarihsel 1 aylık near-miss verisinde net pozitif winner combo'lar live trade'e dahil edilecek.

User onay: 2026-04-28 sohbet sonu, "B uygulayalım".

## Riske Karşı Uyarı (önce oku)

**Sample boyutları KÜÇÜK** (3-11 trade her combo için):
- %95 binomial confidence interval'ları %5-85% arası → istatistiksel kesinlik DÜŞÜK
- 1 ay tek piyasa rejimi (BTC rally trendi) → out-of-sample test yok
- 27 winner / 200 combo cherry-pick olabilir
- Bot auto_trade ON, gerçek $20 R / 20x lev / $4000 notional poz açar
- HYPE ve APT son 7 günde zayıfladı (HYPE: 4 BE / 0 TP2; APT: -1.06R)

**Beklenti**: 1 ay sonunda bot'un performansı izlenmeli. Negatif combo'lar geri alınmalı.

## Eklemeler (Tam Liste)

### `_1h_trade_combos`

```json
{
    "TSLA/USDT": ["sweep_mss", "fvg_retrace"],         ← TSLA fvg ekle (eski: sadece sweep)
    "NVDA/USDT": ["ifvg_entry"],                        // mevcut
    "SOL/USDT":  ["breaker_block"],                     ← YENİ
    "HYPE/USDT": ["breaker_block", "fvg_retrace"],      ← YENİ (2 concept)
    "LINK/USDT": ["breaker_block"],                     ← YENİ
    "AVAX/USDT": ["breaker_block"]                      ← YENİ
}
```

### `_counter_trend_exempt`

```json
[
    "ADA/USDT:sweep_mss:1h:long",            // mevcut (4/6 TP2, +7.98R)
    "ADA/USDT:fvg_retrace:1h:long",          ← YENİ (3/8 TP2, +5.48R)
    "ADA/USDT:breaker_block:1h:long"         ← YENİ (1/3 TP2, +2.32R)
]
```

## Tarihsel Kanıt (1 ay, 27 serious winner combo)

| # | Combo | Sample | TP2 | SL | BE | Net R | Avg/trade | Source |
|---|-------|:-:|:---:|:--:|:--:|:-----:|:---------:|--------|
| 1 | ADA sweep_mss 1h long ✅ | 6 | 4 | 0 | 2 | +7.98 | +1.33 | Mevcut bypass |
| 2 | TSLA sweep_mss 1h short ✅ | 4 | 4 | 0 | 0 | +7.55 | +1.89 | Mevcut combo |
| 3 | **SOL breaker_block 1h long** | 8 | 4 | 1 | 3 | **+7.15** | **+0.89** | YENİ combo |
| 4 | NEAR disp_ob 15m long | 8 | 3 | 0 | 5 | +6.75 | +0.84 | disp_ob NM (skip) |
| 5 | CL fvg_retrace 1h short ✅ | 7 | 3 | 0 | 4 | +6.53 | +0.93 | Mevcut (CL pair) |
| 6 | **HYPE fvg_retrace 1h long** | 11 | 2 | 0 | 9 | **+5.73** | +0.52 | YENİ (BE-heavy) |
| 7 | **ADA fvg_retrace 1h long** | 8 | 3 | 1 | 4 | **+5.48** | +0.69 | YENİ bypass |
| 8 | TSLA sweep_mss 15m long | 10 | 4 | 3 | 3 | +5.01 | +0.50 | R010 yiyor (skip) |
| 9 | **LINK breaker_block 1h short** | 6 | 2 | 0 | 4 | **+4.64** | +0.77 | YENİ combo |
| 10 | **TSLA fvg_retrace 1h long** | 6 | 2 | 0 | 4 | **+4.64** | +0.77 | YENİ combo |
| 11 | **HYPE breaker_block 1h short** | 5 | 2 | 0 | 3 | **+4.43** | +0.89 | YENİ combo |
| 17 | **AVAX breaker_block 1h long** | 5 | 1 | 0 | 4 | **+2.75** | +0.55 | YENİ combo |
| 22 | **ADA breaker_block 1h long** | 3 | 1 | 0 | 2 | **+2.32** | +0.77 | YENİ bypass (sample küçük) |

**Toplam ek (8 combo + 2 bypass)**: 52 setup, +37.14R / 30 gün
**Yıllık projeksiyon**: ~+445R/yıl

## Atlanan Combo'lar (gerekçe)

| Combo | Sample | Net R | Atlama Sebebi |
|-------|:-:|:--:|---------------|
| NEAR disp_ob 15m long | 8 | +6.75 | `_nearmiss_concepts: ["displacement_ob"]` — disp_ob hep NM, kural değişimi |
| TSLA sweep 15m long | 10 | +5.01 | R010 SL <0.5% sermaye sorunu (Lev 20x cap) |
| NEAR ifvg 1h short | 5 | +3.15 | btc_conflict bypass kodu yok (4-5 saatlik iş) |
| TAO disp_ob 15m short | 5 | +2.75 | disp_ob NM kuralı |
| LINK fvg 1h long | 15 | +2.79 | Avg sadece +0.18R/trade — user reddetti |
| APT ifvg 1h short | 8 | +2.94 | Son 7 gün -1.06R 🔴 (trend tersi) |

## Negatif Combo'lar (mevcut filter doğru reject ediyor — DOKUNMA)

| Combo | n | TP2 | SL | Net R |
|-------|:-:|:---:|:--:|:-----:|
| DOGE ifvg 1h short | 29 | 2 | 16 | -10.69R |
| BCH fvg 1h long | 16 | 0 | 10 | -9.23R |
| AVAX ifvg 1h short | 11 | 0 | 9 | -9.04R |
| TSLA breaker 1h long | 10 | 0 | 8 | -7.99R |
| DOT ifvg 15m long | 14 | 0 | 8 | -7.12R |
| PEPE ifvg 15m | 26 | 0 | 13 | -10.86R |
| ... |

Mevcut filter'lar (counter_trend, btc_conflict, 1h_observation, R010, nearmiss_tier) bunları doğru reddediyor. **Filter'lara dokunulmayacak**.

## Uygulama Adımları (Sohbet Devam Ederse Yapılacak)

1. ☐ `config/config.json` düzenle:
   - `_1h_trade_combos` 4 yeni pair ekle (SOL, HYPE, LINK, AVAX)
   - TSLA combo'ya `fvg_retrace` ekle
   - HYPE'a 2 concept ekle (breaker, fvg)
   - `_counter_trend_exempt` 2 yeni ADA combo ekle (fvg, breaker)
2. ☐ JSON syntax verify: `python -c "import json; json.load(open('config/config.json'))"`
3. ☐ Git commit: `feat(config): plan B combo expansion (8 winners — config-only)`
4. ☐ Git push origin master → Railway autodeploy
5. ☐ Bot restart sonrası log'da yeni combo'lar tetiklenirse `_1h_trade_combos` mesajı görmek
6. ☐ 1 hafta sonra **DB'den her yeni combo'nun outcome dağılımı** kontrolü
7. ☐ Negatif combo varsa geri al

## İzleme Plan (Sonra)

Yeni 8 combo tetiklendiğinde DB'de tracked_signals olarak kaydolur. 1-2 hafta sonra:

```sql
-- Plan B sonrası live trade'ler
SELECT pair, strategy_name, status, pnl_pct, signal_time
FROM tracked_signals
WHERE created_at > '2026-04-28' AND
  (pair IN ('SOL/USDT','HYPE/USDT','LINK/USDT','AVAX/USDT')
   OR (pair = 'TSLA/USDT' AND strategy_name LIKE '%fvg%')
   OR (pair = 'ADA/USDT' AND strategy_name IN ('PA (fvg_retrace)', 'PA (breaker_block)')))
ORDER BY id DESC;
```

Karar kriteri (her combo için):
- 5+ tracked_signal sonrası avg_r kontrol
- Negatif (-0.5R altı) → combo'dan çıkar
- Pozitif (+0.3R üstü) → tut, daha çok izle
- Marjinal → tut, sample biriksin

## Konuşmadaki Önemli Notlar

- LINK fvg 1h long combo'ya **EKLENMEDİ** (avg +0.18R, BE-heavy)
- TSLA 15m sweep_mss long için R010 yumuşatma reddedildi (sermaye + cap sorunları)
- HL bot Railway deployed (2026-04-27), 18 pair, observation mode (auto_trade kapalı)
- Lighter parity 19/19 ✅
- Vault şu an 3-bot mimari (Bitget + Lighter + HL)

## Kaynak

- Tam tarama query: `filtered_signals WHERE pair=ANY(WL) AND outcome NOT IN ('pending','entry_reached') GROUP BY pair, concept, tf, dir HAVING n>=3`
- DB scope: 2026-03-28 → 2026-04-28 (1 ay)
- 2330 closed near-miss WL pair'lerden
- Fee: 0.053R round-trip (her trade)
