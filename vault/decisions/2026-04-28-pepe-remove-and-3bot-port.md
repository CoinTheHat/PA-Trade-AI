---
title: PEPE WL'den Çıkartıldı + 3-Bot WL-Only & disp_ob Retire Port
tags: [decision, pair, retire, parity, 2026-04]
date: 2026-04-28
status: active
related:
  - "[[decisions/2026-04-28-wl-only-mode]]"
  - "[[decisions/2026-04-28-displacement-ob-retire]]"
  - "[[entities/exchanges/bitget]]"
  - "[[entities/exchanges/lighter]]"
  - "[[entities/exchanges/hyperliquid]]"
---

# PEPE WL Remove + 3-Bot WL-Only & disp_ob Retire Port

## Karar

1. **PEPE/USDT** WL'den çıkartılacak (3 bot Railway env'de) — kanıtlanmış zarar
2. **WL-only mode** ve **disp_ob retire** Lighter ve HL repolarına port edildi
3. PEPE Bitget config `_nearmiss_pairs`'ten temizlendi (WL'den çıkınca etkisiz)
4. Lighter config `_nearmiss_pairs` da boşaltıldı (PEPE temizliği)

User onay (2026-04-28): "onaylıyorum. diğerlerinde değişken yok pair için"

## Commitler

| Repo | Commit | İçerik |
|------|--------|--------|
| **Bitget** (PA-Trade-AI) | `7b6b842` | `_nearmiss_pairs: []` (PEPE çıkartıldı) |
| **Lighter** (Pa-Lighter) | `e66ce4f` | WL-only patch + disp_ob retire + PEPE NM cleanup |
| **HL** (Hl_Trade) | `d5240f5` | WL-only patch + disp_ob retire |

## PEPE Performans Kanıtı (90g)

### Live Tracked (10 trade)
```
TP2: 1   SL: 6   BE: 3
NET: -3.58R   ❌ EN KÖTÜ WL PAIR
```

21 WL pair sıralamasında dipte. Sadece DOT (-1.99R), ADA (-0.92R), CL (-0.75R) negatif ama PEPE'nin yarısı kadar bile değil.

### Near-Miss (143 sample)
```
TP2:    4 (+7.76R)
TP1:    0
BE/be_exit: 93 (+25.11R)
SL:    46 (-46.00R)
─────────────────────
NET: -13.13R   ❌
```

### Slice Bazlı Pozitif (sample küçük)
| Slice | n | tp2 | sl | net |
|-------|---:|---:|---:|---:|
| breaker_block 1h long | 3 | 2 | 0 | +4.15R |
| fvg_retrace 15m long | 18 | 1 | 2 | +3.99R |
| fvg_retrace 15m short | 15 | 0 | 1 | +2.78R |

### Slice Bazlı Negatif (büyük)
| Slice | n | tp2 | sl | net |
|-------|---:|---:|---:|---:|
| ifvg_entry 15m long | 11 | 0 | 6 | -4.65R |
| ifvg_entry 15m short | 16 | 0 | 7 | -4.57R |
| fvg_retrace 1h long | 8 | 0 | 5 | -4.19R |

**Verdict**: Pozitif slice'lar küçük sample, negatif slice'lar daha büyük ve daha negatif. Net efekti zarar.

## Non-WL Pair Winner Analizi (60g, n>=5)

```
WINNERS (net > +2R, n>=5):  0 pair
MARGINAL (-2R..+2R):        14 pair
LOSERS  (net < -2R):        14 pair
```

En iyi marginal: INTC +0.89R/8, FARTCOIN +0.43R/11. **Hiçbiri WL'e eklenmeye değer değil.**

## 3-Bot Parity Sonrası Konfigürasyon

### Bitget (`config/config.json`)
```json
"active_concepts": ["fvg_retrace", "breaker_block", "sweep_mss"],
"_nearmiss_concepts": [],
"_nearmiss_pairs": [],
```

### Lighter (`config/config.json`)
```json
"active_concepts": ["fvg_retrace", "breaker_block", "sweep_mss", "ifvg_entry"],
"_nearmiss_concepts": [],
"_nearmiss_pairs": [],
```
⚠️ **Not**: Bitget'te `ifvg_entry` aktif değil (eski karar?), Lighter'da aktif. Bu kasıtlı mı kontrol edilmeli.

### HL (`config/config.json`)
```json
"active_concepts": ["fvg_retrace", "breaker_block", "sweep_mss"],
"_nearmiss_concepts": [],
"_nearmiss_pairs": [],
```

## ⚠️ User Eylemi — Railway Env'lerde PEPE'yi Çıkar

3 botun Railway service'lerinde **`PAIR_WHITELIST`** env var'ından `PEPE/USDT,` çıkartılmalı:

**Önce** (mevcut):
```
BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT,TAO/USDT,HYPE/USDT,DOGE/USDT,PEPE/USDT,SUI/USDT,TSLA/USDT,ADA/USDT,BNB/USDT,LINK/USDT,BCH/USDT,APT/USDT,NVDA/USDT,DOT/USDT,NEAR/USDT,AAVE/USDT,AVAX/USDT,CL/USDT
```

**Sonra** (20 pair):
```
BTC/USDT,ETH/USDT,SOL/USDT,XRP/USDT,TAO/USDT,HYPE/USDT,DOGE/USDT,SUI/USDT,TSLA/USDT,ADA/USDT,BNB/USDT,LINK/USDT,BCH/USDT,APT/USDT,NVDA/USDT,DOT/USDT,NEAR/USDT,AAVE/USDT,AVAX/USDT,CL/USDT
```

Note: HL ve Lighter'da TSLA/NVDA/CL native olarak yok, env'lerinde de zaten yok. Crypto subset yeterli.

## İzleme Plan

1 hafta sonra kontrol edilecek:
- PEPE sinyali sıfırlandı mı (DB'de yeni PEPE kaydı yok)
- 3 bot scan_logs cycle latency düştü mü (24/40 → 20/21)
- DOT, ADA, CL marjinal negatifler iyileşti mi (Plan B + bypass etkisi)
- Lighter ifvg_entry parity kararı (Bitget'e port edilecek mi?)

## Geri Alma

PEPE'yi geri açmak için:
1. Railway env'lere `PEPE/USDT` ekle
2. Eğer regimi değişti veya yeni edge bulundu

## Kaynak

- Bitget DB sorgu 2026-04-28 (90g tracked + filtered)
- 60g non_wl_volume_observation analizi
- User talebi: "non wl de karlı pair var mı bu arada ona göre ekleriz. ayrıca pepe karlı değil sanırım onu da wl pairdan kaldırma taraftarıyım"
- Plan B [[decisions/2026-04-28-plan-b-combo-expansion]]
- WL-only mode [[decisions/2026-04-28-wl-only-mode]]
- disp_ob retire [[decisions/2026-04-28-displacement-ob-retire]]
