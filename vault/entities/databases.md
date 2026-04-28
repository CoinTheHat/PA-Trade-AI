---
title: Database Instances (Bitget + Lighter + HL ayrı)
tags: [entity, infrastructure, database]
date: 2026-04-28
status: active
related:
  - "[[entities/exchanges/bitget]]"
  - "[[entities/exchanges/lighter]]"
  - "[[entities/exchanges/hyperliquid]]"
---

# Database Instances

Üç bot **AYRI PostgreSQL instance'ları** kullanıyor (Railway'de üç ayrı service).

## Instance Haritası

| Bot | Railway Proxy | Port | Veri |
|-----|---------------|------|------|
| **Bitget** | `yamabiko.proxy.rlwy.net` | 11417 | Bitget bot tracked_signals, filtered_signals, trades, scan_logs, position_trail_state |
| **Lighter** | `turntable.proxy.rlwy.net` | 42638 | Lighter bot aynı tablolar, ayrı veri |
| **Hyperliquid** | `switchback.proxy.rlwy.net` | 54999 | HL bot aynı tablolar, ayrı veri (2026-04-27 production) |

Gerçek credential'lar `.env` dosyalarında (gitignored):
- `C:\Users\atknl\Desktop\TradeAI\.env` → Bitget DB
- `C:\Users\atknl\Desktop\TradeAI-lighter\.env` → Lighter DB
- `C:\Users\atknl\Desktop\TradeAI-hl\.env` → HL DB

Connection string'leri (Claude Code'un sorgu yapabilmesi için referans):
- Bitget: `.env` → `DATABASE_URL`
- Lighter: `.env` → `DATABASE_URL`
- **HL**: `postgresql://postgres:QNvkgcHNrGspoFWRGgRNcPIluiBCjyUY@switchback.proxy.rlwy.net:54999/railway`

⚠️ Bu credential'lar GİT'E COMMIT EDİLMEMELİ — sadece local vault'ta referans için. `.gitignore` kontrol edilmeli.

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

- Üç DB AYRI → aynı trade ID'leri farklı bot'larda farklı sinyalleri ifade edebilir (ör: Bitget #294 = DOGE auto-trade, Lighter #294 ve HL #294 farklı şeyler)
- Dashboard hangi DB'yi okursa o botun verisini gösterir
- Parity analizi için üç DB'yi ayrı ayrı sorgulamak gerek, sonra karşılaştırmak

## Parity Sorgu Örneği (3-bot karşılaştırma)

Aynı sinyalin 3 bot'ta nasıl davrandığını görmek için:

```sql
-- Her DB'de ayrı ayrı çalıştır:
SELECT pair, strategy_name, status, score, signal_time
FROM tracked_signals
WHERE pair = 'SUI/USDT' AND created_at > NOW() - INTERVAL '24 hours'
ORDER BY id DESC;

-- Filter sebepleri için:
SELECT pair, concept, reason, score, signal_time
FROM filtered_signals
WHERE pair = 'SUI/USDT' AND created_at > NOW() - INTERVAL '24 hours'
ORDER BY id DESC;
```

## Not (2026-04-20 tarihli hata)

Lokal Lighter `.env` dosyasında yanlışlıkla Bitget DATABASE_URL'i yazılıymış (muhtemelen kopyalama hatası). İki bot'un aynı DB'yi paylaştığı sanılmıştı — düzeltildi. Gerçekte ayrılar. Canlı Railway service'lerinde ayrı DB'ler her zaman.

## Kaynak

- Kullanıcı onayı + Railway service config'leri (2026-04-20)
- HL DB credential 2026-04-28 user tarafından paylaşıldı (3-bot parity sorgu için)
