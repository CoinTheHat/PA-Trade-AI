---
title: Forming Candle Parity (Bitget ↔ Lighter)
tags: [concept, system, parity, active]
date: 2026-04-18
status: active
related:
  - "[[decisions/2026-04-18-align-lighter-to-bitget]]"
  - "[[decisions/2026-04-18-parity-logs-added]]"
  - "[[entities/exchanges/bitget]]"
  - "[[entities/exchanges/lighter]]"
---

# Forming Candle Parity

İki botun (Bitget reference + Lighter derivative) aynı piyasa anında aynı OHLCV verisine sahip olması için alignment kuralı.

## Sorun

Farklı exchange API'leri "last bar" için farklı davranış gösterir:
- **Bitget native `/candles`**: currently-forming bar'ı dahil eder (15m bar'ı 15:00'da başlamış, log zamanı 15:09 ise, 15:00-15:15 bar'ı return eder, OHLC evolving)
- **Lighter native `/candles`**: aynısını yapar — forming bar dahil

İki bot birkaç dakika arayla tarayınca farklı "son bar" gördüğünde → PA Engine farklı sinyal üretebilir (parity break).

## Eski Fix (2026-04-18 öncesi, Lighter'da uygulanmıştı)

Lighter tarafında forming-candle-drop ekledim:
```python
last_open = df.index[-1].timestamp()
if last_open + tf_sec > now_ts:
    df = df.iloc[:-1]  # forming drop
```

**Ama**: Bitget'te bu fix yoktu → fark doğdu:
- Bitget 15m @ 15:09 UTC: `bars=960 last_ts=15:00` (forming dahil)
- Lighter 15m @ 15:09 UTC: `bars=959 last_ts=14:45` (forming dropped)

Parity log'larında yakalandı — real divergence.

## Yeni Karar (2026-04-18)

Bitget çalışıyor, Lighter ona benzetilir → Lighter'dan forming-drop **kaldırıldı**.

```python
# align with Bitget: keep forming bar
if not df.empty and len(df) > limit:
    df = df.tail(limit)   # only N+1 normalization
```

## Post-Fix Durumu (2026-04-18 15:31 UTC)

| TF | Bitget | Lighter |
|----|--------|---------|
| 15m | bars=960 last_ts=15:30 UTC | bars=960 last_ts=15:30 UTC ✅ |
| 1h | bars=241 last_ts=15:00 UTC | bars=241 last_ts=15:00 UTC ✅ |
| 4h | bars=61 last_ts=12:00 UTC | bars=61 last_ts=12:00 UTC ✅ |
| 1d | bars=150 last_ts=4/17 20:00 UTC | bars=150 last_ts=4/17 20:00 UTC ✅ |

1d off-by-one problemi de aynı fix ile çözüldü — Lighter'ın 1d bar'ı da forming'di, drop olunca bir gün geriye kayıyordu.

## İrreducible Farklar

OHLC tam eşit değil — CEX (Bitget) vs DEX (Lighter) microstructure:
- Close fiyatları ~$49 diff (BTC'de normal, market spread)
- Wick'ler ~$64 diff
- Volume farklı (farklı order flow)

Bu farklar PA Engine scoring'ini genelde etkilemiyor — major setup'lar aynı yerde oluşuyor. TAO fvg_retrace counter_trend_reject iki botta da aynı çıktı → PA logic parity ✅.

## Kaynak

- `exchange/lighter_exchange.py` → `get_ohlcv()` (bitmiş hali)
- `exchange/ccxt_exchange.py` → `fetch_ohlcv()` (Bitget, forming dahil — dokunulmadı)
- `scanner/market_scanner.py` → `[PARITY-BAR]` + `[PARITY-SIG]` log helper'ları
- Lighter commit: `86da429` (2026-04-18)
- Bitget commit: `0c57186` (sadece parity log ekleme, logic aynı)
