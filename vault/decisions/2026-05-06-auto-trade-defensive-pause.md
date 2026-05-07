---
title: Auto-trade defensive pause — high volatility regime
tags: [decision, 2026-05, auto-trade, regime]
date: 2026-05-06
status: superseded
related:
  - "[[decisions/2026-05-07-auto-trade-reactivate]]"
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
  - "[[decisions/2026-04-19-signal-only-mode-semantics]]"
  - "[[syntheses/2026-05-06-volatility-regime-diagnosis]]"
  - "[[concepts/tier_system]]"
---

# Auto-trade defensive pause — high volatility regime

> SUPERSEDED 2026-05-07 by [[decisions/2026-05-07-auto-trade-reactivate]] — pair-level blacklist (DOT/ADA/AVAX) ile kanama kaynagi kapandi, defensive pause kaldirildi. 1 gun aktif kaldi.

**Karar:** `config/config.json` → `auto_trade.enabled: true → false`. Bot signal-only modda çalışmaya devam eder, sinyaller Telegram'a gelir, `filtered_signals` outcome tracking aktif kalır. Order placement durur.

**Commit:** `4b0e6ee` — `chore(autotrade): disable — high volatility regime defensive pause`. Railway autodeploy ile canlıya gitti.

**Açık pozisyon:** 0 (`scripts/_check_bitget_state.py`) — temiz başlangıç, açık trade etkilenmedi.

---

## Why

Üç farklı boyutta eş zamanlı regime bozulması. Detaylı sayısal tanı: [[syntheses/2026-05-06-volatility-regime-diagnosis]].

### 1) Tier sistemi son 7 günde bozuldu (yön agnostik)
- 30d **A tier**: 25 trade, +0.61R, %16 WR — historically pozitif
- 7d **A tier**: 8 trade, **-1.69R**, **5/8 SL**
- 7d'de SL'lerin %71'i A tier (hem long hem short tarafta) → trend okuması false-positive veriyor

### 2) 4h entry kanalı çöktü
- 30d **tf=4h zoneTF=4h**: 17 trade, **+16.00R**, %58.8 WR ⭐ (botun yıldız kanalı)
- 14d aynı kanal: 4 trade, **-4.00R**, 0 TP
- 7d aynı kanal: 3 trade, **-3.00R**, 0 TP

### 3) 15m entry öldü
- 7d near-miss: `15m × fvg_retrace`, `15m × ifvg_entry`, `15m × breaker_block` → **93 örnek, 0 TP**
- 15m candle yön sinyali vermeden noise'a doluyor → SL'leniyor

### Net
- Volatilite indeksi yüksek + tüm TF'lerde whipsaw → SL slippage'i de büyütüyor
- Tek ayakta kalan: 1h ve 4h breaker_block + 1h sweep_mss (yapısal pattern'ler)
- 7d net real live: **-2.94R** (13 trade: 4 TP / 2 BE / 7 SL)

## What changed

```diff
"auto_trade": {
-    "enabled": true,
+    "enabled": false,
    "risk_r_usdt": 20.0,
    ...
}
```

Tek satır config. Sinyal pipeline'ı (`scanner/market_scanner.py:2932`) `if auto_enabled and self.order_manager` gate'i sadece order placement'i durdurur — Telegram emit ve outcome tracking etkilenmiyor.

## Bu pencerede ne yapılacak / yapılmayacak

**Yapılacak:**
- Sinyaller Telegram'a gelmeye devam → manuel high-conviction setup'lara user eli
- `filtered_signals` outcome tracking devam → regime düzelmesi sayısal görülecek
- Günlük `_analyze_recent_pnl.py` + `_analyze_tier_7d.py` + `_analyze_tf_perf.py` ile gözlem

**Ertelendi (auto açıldıktan sonra düşünülecek):**
- B tier universal near-miss filtresi (auto kapalıyken gerek yok)
- A tier loss-streak guard
- 15m concept disable
- `_1h_trade_combos` genişletme
- counter_trend concept-aware soft (önceden bekleyen plan: sadece `sweep_mss LONG` için fee-adjusted +0.434R/trade)

## Reactivasyon kriterleri (3'ü birden)

1. **7d net live + paper R ≥ +1.5R** (signal-only modunda manuel kontrol bile pozitif olmalı)
2. **Son 5 trade'de ≥ 2 TP** (BE değil, gerçek TP)
3. **15m near-miss WR ≥ %5** (37+ örnek üstü) — 15m timing geri geliyor sinyali

3'ü birden olunca:
1. `auto_trade.risk_r_usdt: 20 → 10` (yarısı), 1 hafta gözle
2. Sonra `20`'a çık, normal mod

## Önceki durum referansı

Auto-trade params [[decisions/2026-04-20-r20-scale-up]] ile R=$20'a çıkmıştı. Reactivasyon önce R=$10'a düşürülerek yapılır, defensive ramp.

`mode: signal_only` semantiği [[decisions/2026-04-19-signal-only-mode-semantics]] — auto-trade'i engellemiyordu, ayrı flag. Bu karar `auto_trade.enabled` flag'ini doğrudan kapattı.
