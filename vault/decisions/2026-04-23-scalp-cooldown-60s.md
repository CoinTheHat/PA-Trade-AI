---
title: Scalp Cooldown 300s → 60s (live-backtest parity)
tags: [decision, parity, cooldown, 2026-04]
date: 2026-04-23
status: active
related:
  - "[[concepts/tier_system]]"
---

# Scalp Hierarchy Cooldown: 300s → 60s

## Karar

`SCAN_HIERARCHIES` scalp (4h/1h/15m) cooldown'u **300s'den 60s'ye** düşürüldü. Hem Bitget hem Lighter repo'larında aynı değişiklik.

## Problem

Backtest ile live arasında setup detection latency mismatch:

| | Setup Detection | Zone Touch |
|---|:--:|:--:|
| **Backtest** | 15m bar close + 1m walk-forward | 1m granularity |
| **Live (eski)** | Her 5 dakikada bir (cooldown 300s) | 1m LimitWatcher |
| **Live (yeni)** | Her 1 dakikada bir (cooldown 60s) | 1m LimitWatcher |

### Somut senaryo (eski davranış)

1. 15m bar :15'te kapandı, BTC sweep + CISD oluştu
2. Fiyat hemen zone'a döndü (:16-:17)
3. Scanner 5dk cooldown'ı dolmadığı için :18-:20'ye kadar analyze etmedi
4. :18'de detect ettiğinde fiyat zone'dan çıkmış olabilir → kaçırılmış trade

Backtest'te bu senaryo setup :15'te detect edilir → :16'da zone touch → entry ✅

## Değişiklik

**Bitget** (`TradeAI/scanner/market_scanner.py:91`):
```python
# ÖNCE
{"htf": "4h", "mtf": "1h", "ltf": "15m", "cooldown": 300},    # 5 min — primary (matches analysis_interval)
# SONRA
{"htf": "4h", "mtf": "1h", "ltf": "15m", "cooldown": 60},     # 1 min — match backtest/analysis_interval
```

**Lighter** (`TradeAI-lighter/scanner/market_scanner.py:91`): aynı değişiklik.

Swing (900s = 15dk) ve Position (3600s = 1h) cooldown'ları **değişmedi** — bu hierarchy'ler zaten daha uzun TF'lerden çalıştığı için 300-900s latency problematik değil.

## Beklenen Etki

### Olumlu
- 15m setup detection gecikmesi **0-5dk → 0-1dk**
- Backtest-live parity yakın
- Hızlı piyasa hareketlerinde kaçırma azalır
- Canlı/backtest kıyaslama güvenilirliği artar

### Risk
- **PA scoring workload ~5x artar** (scalp her dakika, eski 5 dakikada bir)
- Scan cycle ~8s → ~15-25s olur (60s cycle içinde rahat sığar)
- OHLCV fetch değişmez (zaten her cycle fetch ediliyor)
- API load değişmez

### İzlenecek
- `Scan cycle #N — Nmin` log'ları: cycle arası ≤70s olmalı
- CPU/memory metrik (Railway dashboard)
- 2-4 saat stabil kalırsa OK, aşarsa swing cooldown'ı da düşürmek yerine scalp'i 90s'ye çekeriz

## Kaynak

- Bitget commit: `<tba>` (post-push)
- Lighter commit: `<tba>` (post-push)
- Cron analysis context: [[concepts/tier_system]] hierarchy-based detection
