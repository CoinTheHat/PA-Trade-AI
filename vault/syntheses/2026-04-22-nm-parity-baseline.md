---
title: Near-Miss Parity Baseline (post-BBO-fix)
tags: [synthesis, lighter, bitget, parity, baseline, 2026-04]
date: 2026-04-22
status: active
related:
  - "[[decisions/2026-04-22-lighter-bbo-fix]]"
  - "[[decisions/2026-04-22-lighter-parity-round2]]"
  - "[[syntheses/2026-04-22-lighter-vs-bitget-chatgpt-audit]]"
---

# Near-Miss Parity Baseline — 2026-04-22 16:15 UTC

## Amaç

BBO fix (`e7d31f3`, ~12:00 UTC deploy) + parity round 2 (`bd1179d`) sonrası Bitget ↔ Lighter near-miss üretiminin parity sağlayıp sağlamadığını 24 saat boyunca takip etmek. Bu sayfa **baseline snapshot**'tır — yarın (2026-04-23) aynı query ile tekrar çekip fark bakılacak.

## Snapshot Anchor

- **Alındığı an**: 2026-04-22 ~16:15 UTC
- **Bitget DB last row**: `id=3065  created_at=2026-04-22T16:13:28Z  total=2245`
- **Lighter DB last row**: `id=343   created_at=2026-04-22T14:59:40Z  total=343`
- Raw JSON: `raw/parity-logs/2026-04-22-nm-baseline.json`

## Pair Listesi (21)

`BTC ETH SOL XRP TAO HYPE DOGE PEPE SUI TSLA ADA BNB LINK BCH APT NVDA DOT NEAR AAVE AVAX CL` — hepsi `/USDT`.

## Son 4 Saat Karşılaştırma (BBO-fix sonrası penceresi)

| Pair | Bitget 4h | Lighter 4h | Fark |
|------|----------:|-----------:|:-----|
| AAVE | 2 | 2 | ✅ identik |
| HYPE | 1 | 1 | ✅ identik |
| NVDA | 0 | 2 | 🟢 L+2 |
| BCH | 0 | 1 | 🟢 L+1 |
| CL | 1 | 0 | 🔴 Lighter listesinde yok |
| Diğer 16 | 0 | 0 | ✅ sakin piyasa |
| **TOPLAM** | **4** | **6** | Lighter +2 |

## Son 24 Saat Toplam (referans)

| Metrik | Bitget | Lighter |
|--------|-------:|--------:|
| Toplam NM (24h) | 51 | 41 |
| Toplam NM (48h) | 86 | 77 |
| Toplam NM (all-time) | 2245 | 343 |

## Per-Pair All-Time (24h kolonu ile)

| Pair | B_all | L_all | B_24h | L_24h | Not |
|------|------:|------:|------:|------:|-----|
| BTC | 75 | 10 | 2 | 2 | |
| ETH | 82 | 7 | 3 | 1 | |
| SOL | 109 | 15 | 1 | 1 | |
| XRP | 69 | 13 | 2 | 2 | |
| TAO | 127 | 22 | 5 | 3 | |
| HYPE | 122 | 18 | 2 | 2 | |
| DOGE | 114 | 17 | 2 | 3 | |
| **PEPE** | **137** | **0** | 5 | 0 | 🔴 Lighter'da market yok |
| SUI | 115 | 18 | 2 | 2 | |
| TSLA | 51 | 3 | 0 | 0 | |
| ADA | 92 | 19 | 1 | 2 | |
| BNB | 74 | 5 | 3 | 0 | |
| LINK | 89 | 8 | 2 | 1 | |
| BCH | 51 | 8 | 0 | 1 | |
| APT | 71 | 17 | 0 | 5 | L>B (yeni) |
| NVDA | 36 | 4 | 0 | 2 | L>B (yeni) |
| DOT | 127 | 11 | 1 | 4 | L>B (yeni) |
| NEAR | 120 | 10 | 3 | 3 | |
| AAVE | 119 | 24 | 5 | 5 | ✅ identik |
| AVAX | 80 | 15 | 8 | 2 | B>L (anormal, incele) |
| **CL** | **38** | **0** | 4 | 0 | 🔴 Lighter'da market yok |

## Yorum

### Parity sağlandı (✅)
- AAVE: 24h=5/5, 4h=2/2 — piyasa hareketine iki bot da identik tepki veriyor
- HYPE: 24h=2/2, 4h=1/1 — aynı
- Ortalama oran 24h: 51/41 = 1:0.80 (önceki penceredeki 1:0.53'ten iyileşme)
- Son 4h'de Lighter hatta biraz önde (4 vs 6)

### Yapısal farklar (bug değil)
- **PEPE + CL Lighter'da toplam 0** — Lighter exchange listesinde market_index yok. Değişmez.
- **AVAX 24h B=8 vs L=2** — piyasa timing/filter farkı olası, birkaç gün izle

### İlginç ters yönlü farklar
- **APT / NVDA / DOT Lighter'da daha aktif** (24h penceresinde Bitget'te az/yok)
- Bu, Lighter'ın kendi başına düzgün taradığının kanıtı

## Karşılaştırma Query (yarın için)

Bu tam aynı query yarın çalıştırılacak:

```sql
SELECT pair,
       COUNT(*) AS all_time,
       COUNT(*) FILTER (WHERE created_at > now() - interval '4 hours')  AS h4,
       COUNT(*) FILTER (WHERE created_at > now() - interval '24 hours') AS h24,
       MAX(id) AS last_id,
       MAX(created_at) AS last_ts
FROM filtered_signals
WHERE pair IN (
  'BTC/USDT','ETH/USDT','SOL/USDT','XRP/USDT','TAO/USDT','HYPE/USDT',
  'DOGE/USDT','PEPE/USDT','SUI/USDT','TSLA/USDT','ADA/USDT','BNB/USDT',
  'LINK/USDT','BCH/USDT','APT/USDT','NVDA/USDT','DOT/USDT','NEAR/USDT',
  'AAVE/USDT','AVAX/USDT','CL/USDT'
)
GROUP BY pair
ORDER BY pair;
```

**İki DB'de ayrı ayrı** (`yamabiko...11417` Bitget, `turntable...42638` Lighter).

## Delta Kontrolü (yarın)

Baseline'dan sonraki yeni near-miss'leri bulmak için:

```sql
-- Bitget: yeni NM'ler (id > 3065)
SELECT id, pair, concept, timeframe, outcome, created_at
FROM filtered_signals
WHERE id > 3065 AND pair IN (...) ORDER BY id;

-- Lighter: yeni NM'ler (id > 343)
SELECT id, pair, concept, timeframe, outcome, created_at
FROM filtered_signals
WHERE id > 343 AND pair IN (...) ORDER BY id;
```

Sonra timestamp'e göre ±5dk tolerance ile pair/concept/direction eşleştirip parity skor üret:
- **Tam identik** (iki tarafta da aynı): parity hit
- **Sadece B veya sadece L**: parity miss (neden? filter/timing/missing pair?)

## Beklenen Eşikler (yarın check)

- **Iyi**: Son 24h penceresinde `min(B,L) / max(B,L) >= 0.7` (±30% tolerans)
- **Kritik pair'ler identik**: AAVE, HYPE, NEAR, XRP, BTC, SOL — bunların 24h fark ≤1 olmalı
- **Yapısal istisnalar**: PEPE, CL → Lighter sıfır olmaya devam edecek (beklenen)

## Açık Sorular (yarın netleş)

1. AVAX'taki 24h B=8 L=2 farkı yeni 24h penceresinde devam ediyor mu? Evetse scan filter incele.
2. NVDA/APT/DOT Lighter'da niye daha fazla — market volatility farkı mı yoksa filter asymmetry mi?
3. `spread_touch=True` trigger oldu mu? Kaç kez?
4. Herhangi bir gerçek `tracked_signal` tetiklendi mi (Lighter'da)?

## Kaynak

- Bitget DB: `yamabiko.proxy.rlwy.net:11417`
- Lighter DB: `turntable.proxy.rlwy.net:42638`
- Snapshot JSON: `raw/parity-logs/2026-04-22-nm-baseline.json`
- BBO fix commit: `e7d31f3` (Pa-Lighter.git/main)
- Parity round 2 commit: `bd1179d` (Pa-Lighter.git/main)
