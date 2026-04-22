---
title: Lighter Auto-Trade Disabled (signal_only observation mode)
tags: [decision, lighter, auto-trade, 2026-04]
date: 2026-04-22
status: active
related:
  - "[[decisions/2026-04-22-lighter-parity-round2]]"
  - "[[decisions/2026-04-22-lighter-bbo-fix]]"
  - "[[entities/exchanges/lighter]]"
---

# Lighter Auto-Trade Disabled

## Karar

Lighter bot'un `auto_trade.enabled` → **false**. Signal üretilmeye ve Telegram'a gönderilmeye devam eder, ama gerçek order açılmaz.

Commit: `09635db` (Pa-Lighter.git/main).

## Sebep

Lighter 48 saatte 3 tracked_signal üretti:
- #1 TAO shadow_tp2 (eski, test)
- #2 COIN short fvg_retrace → **cancelled** (zone'a fiyat girmeden 4h expiry)
- #3 SOL long sweep_mss → **cancelled** (aynı)

Cancel sebebinin araştırılması (2026-04-22 gün boyu):
1. Lighter'da SOL 1m OHLC Bitget ile <%0.02 uyumlu → OHLC doğru
2. SOL fiyatı 4h penceresinde **58 dakika** zone içinde kaldı (Bitget ve Lighter'da aynı)
3. Ama LimitWatcher zone touch'ı algılamadı
4. Root cause: Lighter `orderBookDetails` endpoint'inde **bid/ask yok**, sadece `last_trade_price` — stale kalıyor, zone'a değiş algılanmıyor

Ciddi bir veri akışı problemi ortaya çıkınca, gerçek trade açmak güvensiz. Diagnoz + fix tamamlanana kadar observation-only.

## Config (`config.json`)

```json
"auto_trade": {
    "enabled": false,   // was true
    "risk_r_usdt": 10.0,
    "leverage": 10,
    ...
}
```

Diğer alanlar korundu — tekrar açmak bir tıkla mümkün.

## Re-Enable Kriterleri

1. [[decisions/2026-04-22-lighter-bbo-fix]] deploy edildi ve LW_CHECK log'larında `spread_touch` gerçek tetikleme yapıyor
2. Yeni setup'ların %50+'ı zone'a girebildi (cancelled değil)
3. En az 2 başarılı tracked_signal tam lifecycle geçti (setup → entry → TP/SL/BE)

## Kaynak

- DB analizi (Lighter turntable proxy)
- Lighter REST API doğrudan test
- Vault: [[decisions/2026-04-22-lighter-bbo-fix]]
