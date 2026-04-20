---
title: Tier System (S/A/B/C)
tags: [concept, system, active]
date: 2026-04-18
status: active
related:
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/ifvg_entry]]"
  - "[[decisions/2025-XX-displacement-ob-nearmiss]]"
---

# Tier System

Market koşuluna göre sinyal sınıflandırma. Her setup bir tier alır, tier'a göre route edilir (trade / near-miss).

## Tanımlar

| Tier | Koşul | Anlam |
|------|-------|-------|
| **S** | trend=0 AND !ranging | İdeal — yönsüz ama net yapı var |
| **A** | trend≥2 | Güçlü trend yönünde |
| **B** | trend=1 | Hafif trend — marjinal |
| **C** | ranging | Yana seyir / range |

`trend` değişkeni: PA Engine'in HTF bias çıktısı. `0`=nötr, pozitif=yukarı, negatif=aşağı (mutlak değer kullanılır tier'da).

## Concept-Tier Matrix (2026-04-18)

| Concept | S | A | B | C |
|---------|---|---|---|---|
| `fvg_retrace` | ✅ Trade | ✅ Trade | ❌ Near-miss | ✅ Trade |
| `ifvg_entry` | ✅ Trade | ❌ Near-miss | — | ❌ Near-miss |
| `breaker_block` | ✅ Trade | ✅ Trade | ✅ Trade | ✅ Trade |
| `sweep_mss` | ✅ Trade | ✅ Trade | ✅ Trade | ✅ Trade |

**Tier near-miss** olduğunda → `filtered_signals` DB'ye düşer, Telegram'a gitmez, trade açılmaz.

## Near-Miss Mantığı

Tier near-miss olan sinyaller "ne olurdu?" takibi için kaydedilir. Outcome yine izlenir (ulaşır/ulaşmaz SL/TP). Yeterli veri biriktiğinde tier kuralı revize edilebilir.

## Kaynak

- `core/pa_engine.py` → tier assignment + routing
- `PA_DBG` log satırları: `'tier': 'B', 'nearmiss_tier': 'B', 'would_be_score': 79`
