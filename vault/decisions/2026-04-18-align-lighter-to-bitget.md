---
title: Align Lighter OHLCV to Bitget (remove forming-drop)
tags: [decision, parity, 2026-04]
date: 2026-04-18
status: active
related:
  - "[[concepts/forming_candle_parity]]"
  - "[[decisions/2026-04-18-parity-logs-added]]"
  - "[[entities/exchanges/lighter]]"
  - "[[entities/exchanges/bitget]]"
---

# Align Lighter OHLCV to Bitget (2026-04-18)

## Karar

Lighter'ın `get_ohlcv()` fonksiyonundan **forming-candle-drop** fix'i kaldırıldı. Sadece N+1 tail(limit) normalizasyonu kaldı. Bitget zaten forming bar'ı dahil ediyor → iki bot artık aynı "son bar"ı görüyor.

## Gerekçe

Parity log'ları (bkz [[decisions/2026-04-18-parity-logs-added]]) iki issue gösterdi:
1. **15m forming divergence**: Bitget 960 bar (forming dahil), Lighter 959 bar (drop) → farklı son bar → olası farklı sinyal
2. **1d off-by-one**: Lighter 1d bar'ı bir gün geride (aslında forming-drop'un side effect'i)

"Bitget çalışıyor, sistemi Bitget'e benzetiyoruz" (user, 2026-04-18) → reference Bitget.

## Implementation

`exchange/lighter_exchange.py` → `get_ohlcv()`:

**Öncesi:**
```python
if not df.empty:
    tf_sec = self._TF_SECONDS.get(timeframe)
    if tf_sec:
        now_ts = time.time()
        last_open = df.index[-1].timestamp()
        if last_open + tf_sec > now_ts:
            df = df.iloc[:-1]  # drop forming
    if len(df) > limit:
        df = df.tail(limit)
```

**Sonrası:**
```python
# align with Bitget: keep forming bar
if not df.empty and len(df) > limit:
    df = df.tail(limit)   # only N+1 fix
```

## Doğrulama

Post-deploy parity log (2026-04-18 15:31 UTC):
```
Bitget  15m bars=960 last_ts=1776526200 (15:30 UTC, forming)
Lighter 15m bars=960 last_ts=1776526200 ✅
Bitget  1d  bars=150 last_ts=1776470400 (4/17 20:00 UTC)
Lighter 1d  bars=150 last_ts=1776470400 ✅
```

## Commit

- Repo: `Pa-Lighter.git`
- Branch: `lighter-integration` → `main`
- Commit: `86da429`

## İrreducible Diff (bilgi)

OHLC hala tam eşit değil (CEX vs DEX microstructure):
- Close ~$49 diff (BTC)
- Wick ~$64 diff
- Bu PA Engine scoring'i genelde etkilemiyor (TAO counter_trend_reject iki botta da matched)
