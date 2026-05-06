---
title: "`mode: signal_only` semantiği — auto-trade'i engellemiyor"
tags: [decision, auto-trade, mode, 2026-04]
date: 2026-04-19
status: active
related:
  - "[[decisions/2026-04-14-auto-trade-r10-20x]]"
  - "[[decisions/2026-05-06-auto-trade-defensive-pause]]"
  - "[[entities/files/market_scanner]]"
  - "[[entities/exchanges/bitget]]"
---

# `mode: signal_only` Semantiği

## Karar

`mode: signal_only` **auto-trade'i KAPATMIYOR**. Auto-trade gate'i yalnızca `auto_trade.enabled` alanına bakar. Config'de şu kombinasyon kasıtlı olarak kullanılıyor:

```json
"mode": "signal_only",
"auto_trade": { "enabled": true }
```

Bu kasıtlı bir seçim: live trade açık ama "backtest-uyumlu, risk-gate'siz" modda.

## `mode: signal_only` kod içindeki gerçek etkisi

`scanner/market_scanner.py` içinde `is_signal_only = config.get("mode") == "signal_only"` yalnızca **koruma katmanlarını atlamak** için kullanılıyor:

| Satır | Ne atlanıyor |
|-------|--------------|
| [:1139](../../scanner/market_scanner.py:1139) | `validate_trade` risk gate (max open trades, daily loss, drawdown) |
| [:2208](../../scanner/market_scanner.py:2208) | Per-pair signal cooldown |
| [:2250](../../scanner/market_scanner.py:2250) | Correlation + open risk gate |
| [:2605](../../scanner/market_scanner.py:2605) | LimitWatcher pair/direction cooldown |

## Auto-trade gate (gerçek tetikleme)

[market_scanner.py:2889](../../scanner/market_scanner.py:2889):

```python
auto_config = self.config.get("auto_trade", {})
auto_enabled = auto_config.get("enabled", False)
if auto_enabled and self.order_manager:
    # → order açılır
```

`mode` alanına bakmıyor. Yani `mode=signal_only` + `auto_trade.enabled=true` = **canlı auto-trade, risk-gate'siz**.

## Neden kasıtlı

- Backtest davranışına align — backtest'te de cooldown/correlation/daily-loss gate yok
- Live skorların backtest skorlarıyla karşılaştırılabilir olması için gate simetrisi gerek
- PA Engine filtreleri (tier, near-miss, btc_conflict, score threshold, hard reject) zaten çok agresif kesiyor — ekstra risk layer'a gerek görülmedi

## Hala aktif olan korumalar

Risk gate'ler atlansa bile şunlar çalışıyor:
- `max_concurrent_positions: 10`
- Per-symbol `asyncio.Lock` (aynı pair'de paralel trade engeli)
- Duplicate pair check (aynı pair'de açık pozisyon varsa skip)
- Max notional $2000 / max margin $200 cap (sizing içinde)
- SL fail → 3 retry → otomatik kapat
- `/autotrade off` Telegram kill-switch

## Uyarı

Bu kombinasyonda **daily loss limit yok**. Eğer bir gün arka arkaya SL gelirse bot durmaz. Manuel müdahale veya `/autotrade off` gerek.

## Önceki yanlış iddia

Eski vault sayfalarında "auto-trade için mode'u `auto_trade` yapmak gerek" iddiası vardı — bu YANLIŞ. Kod hiçbir zaman `mode == "auto_trade"` kontrol etmedi. Düzeltildi:
- [[decisions/2026-04-14-auto-trade-r10-20x]]
- [[entities/exchanges/bitget]]
- [[index]]

## Kaynak

- Kod okuma: `scanner/market_scanner.py` (2026-04-19 tarihi itibariyle)
- User confirmation: kasıtlı seçim olduğu doğrulandı (chat, 2026-04-19)
