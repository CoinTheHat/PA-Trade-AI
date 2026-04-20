---
title: R-based Position Sizing
tags: [concept, system, active, auto-trade]
date: 2026-04-18
status: active
related:
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
  - "[[concepts/pnl_accounting]]"
  - "[[entities/files/market_scanner]]"
---

# R-based Position Sizing

Live auto-trade için sabit R (risk per trade) formülü.

## Formül

```
R = $10 (sabit, her trade $10 risk)
Leverage = 20x
Margin mode = isolated
Max concurrent positions = 10

entry = signal.entry_price
sl = signal.stop_loss
risk_distance = |entry - sl|

amount_coin = R / risk_distance
amount_usdt = amount_coin * entry    # notional
margin_needed = amount_usdt / leverage
```

## Örnek Hesap (SOL)

```
Entry = $130, SL = $128.70, R = $10, Lev = 20x

risk_distance = |130 - 128.70| = $1.30
amount_coin = $10 / $1.30 = 7.69 SOL
amount_usdt = 7.69 * $130 = $1000 (notional)
margin_needed = $1000 / 20 = $50 (isolated)
liq ≈ %5 (SL %2'de kapatır, liq'e çok uzak)
```

## Safety Caps

- **Max notional**: $2000 (order_manager hard-cap)
- **Max margin**: $200 (notional/lev cap)
- **Zero risk distance check**: `risk_distance <= 0` → skip
- **Max concurrent**: 10 — aşarsa sinyal Telegram'a FYI gider

## Near-Miss Güvenliği

`_handle_signal()` SADECE valid sinyallerle çağrılır. Near-miss'ler `_save_filtered_signal()`'a gider, buraya ulaşmaz.

Akış:
1. PA Engine matches bulur
2. Score <65 veya RR <2.0 → filtered_matches (near-miss)
3. Tier routing → hard reject ise near-miss
4. Counter trend / btc_conflict / zone_touch → near-miss
5. SADECE valid → `_handle_signal()` → auto-trade

## Kaynak

- `scanner/market_scanner.py` → `_handle_signal()` auto-trade bloğu
- `execution/order_manager.py` → `execute_signal()` amount_usdt ile çalışır
- `core/risk_manager.py` → `calculate_position_size()`
