---
title: scanner/market_scanner.py
tags: [entity, file, core]
date: 2026-04-18
status: active
related:
  - "[[entities/files/pa_engine]]"
  - "[[concepts/r_based_sizing]]"
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
  - "[[decisions/2026-04-18-parity-logs-added]]"
---

# scanner/market_scanner.py

Ana döngü. Bot'un kalbı.

## Sorumluluklar

1. **Scan loop**: Her N saniyede (`scan_interval=60`) tüm pair'leri tara
2. **OHLCV fetch**: Hierarchy-based (4h/1h/15m veya 1d/4h/1h)
3. **PA Engine çağrısı**: Her pair için sinyal var mı?
4. **Signal routing**:
   - Valid → `_handle_signal()` → auto-trade veya Telegram approval
   - Invalid → `_save_filtered_signal()` → near-miss DB
5. **LimitWatcher**: Pending entry limit order'ları izle, fill olunca plan order'ları kur
6. **Outcome loop**: Tracked signal'ların TP/SL durumu
7. **Auto-trade init**: Bot başlangıçta tüm pair'ler için isolated + leverage set
8. **Daily summary**: Telegram'a günlük PnL raporu (14:00 İstanbul)

## Kritik Fonksiyonlar

- `scan_pair(pair, hierarchy)` — tek pair tara
- `_handle_signal(signal)` — valid sinyal handler, auto-trade branch burada
- `_save_filtered_signal(...)` — near-miss persist
- `_send_auto_trade_fyi(...)` — Telegram bildirimi

## Parity Logging (2026-04-18)

- `_parity_bar(pair, tf, df)` — scan_pair içinde
- `_parity_sig(pair, hier, concept, ...)` — signal route'larında
- Env var: `PARITY_LOG=1` ile aktif

## Dokunuluş Frekansı

Çok yüksek — yeni feature'lar genelde buraya bağlanır.
