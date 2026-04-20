---
title: Database Instances (Bitget + Lighter ayrı)
tags: [entity, infrastructure, database]
date: 2026-04-20
status: active
related:
  - "[[entities/exchanges/bitget]]"
  - "[[entities/exchanges/lighter]]"
---

# Database Instances

İki bot **AYRI PostgreSQL instance'ları** kullanıyor (Railway'de iki ayrı service).

## Instance Haritası

| Bot | Railway Proxy | Port | Veri |
|-----|---------------|------|------|
| **Bitget** | `yamabiko.proxy.rlwy.net` | 11417 | Bitget bot tracked_signals, filtered_signals, trades, scan_logs, position_trail_state |
| **Lighter** | `turntable.proxy.rlwy.net` | 42638 | Lighter bot aynı tablolar, ayrı veri |

Gerçek credential'lar `.env` dosyalarında (gitignored):
- `C:\Users\atknl\Desktop\TradeAI\.env` → Bitget DB
- `C:\Users\atknl\Desktop\TradeAI-lighter\.env` → Lighter DB

## Şema (Her İki DB'de Aynı)

```
signals
trades
scan_logs
filtered_signals      # near-miss kayıtları
tracked_signals       # canlı outcome takibi
position_trail_state  # trail/BE state persistence
```

## Uyarılar

- İki DB AYRI → aynı trade ID'leri iki DB'de farklı sinyalleri ifade edebilir (ör: Bitget #294 = DOGE auto-trade, Lighter #294 farklı bir şey olabilir)
- Dashboard hangi DB'yi okursa o botun verisini gösterir
- Parity analizi için iki DB'yi ayrı ayrı sorgulamak gerek, sonra karşılaştırmak

## Not (2026-04-20 tarihli hata)

Lokal Lighter `.env` dosyasında yanlışlıkla Bitget DATABASE_URL'i yazılıymış (muhtemelen kopyalama hatası). İki bot'un aynı DB'yi paylaştığı sanılmıştı — düzeltildi. Gerçekte ayrılar. Canlı Railway service'lerinde ayrı DB'ler her zaman.

## Kaynak

Kullanıcı onayı + Railway service config'leri (2026-04-20).
