---
title: TP/SL Caps & Constraints
tags: [concept, system, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/pnl_accounting]]"
  - "[[concepts/r_based_sizing]]"
---

# TP/SL Caps

Sinyal-level cap'ler ve constraint'ler.

## TP Caps

| Parametre | Değer | Config anahtarı |
|-----------|-------|-----------------|
| TP1 cap | **0.8R** | `tp1_cap_r` |
| TP2 cap | **2.5R** | `tp2_cap_r` |

**Neden cap?** Sinyal raw TP'leri çok uzak olabiliyor (3R+). Cap uygulanmadığında partial fill'ler ve BE timing'i bozuluyor. 0.8R/2.5R kombinasyonu backtest'te en iyi çıktı.

## SL Constraints

| Concept | Max SL% | Min SL% |
|---------|---------|---------|
| fvg_retrace | %2 | %0.5 |
| ifvg_entry | %2 | %0.5 |
| breaker_block | %3 | %0.5 |
| sweep_mss | %1 | %0.5 |

Max SL% aşan setup → skip (çok risk, RR bozulur).
Min SL% altı setup → noise ihtimali, skip.

## TP Flow (live)

1. Entry limit order (SL/TP'siz)
2. Entry fill → SL plan order + TP1 plan order yerleştirilir
3. TP1 fill → SL iptal, BE SL + TP2 plan order
4. TP2 fill VEYA BE SL fill → pozisyon kapanır

## Kaynak

- `config/config.json` → `tp1_cap_r`, `tp2_cap_r`
- `core/pa_engine.py` → TP/SL calculation + cap application
- `execution/position_manager.py` → TP1/BE/TP2 lifecycle
