---
title: raw/ — Immutable Source Material
tags: [meta, raw]
status: active
---

# raw/

⚠️ **Claude Code bu klasöre ASLA yazmaz.** Sen (kullanıcı) manuel olarak dump'lar atar, Claude okur ve `sources/` + `concepts/` + `decisions/`'e dağıtır (INGEST).

## Alt Klasörler

- **`live-reports/`**: Haftalık/aylık PnL raporları, Telegram özet dumpları, dashboard export'ları
  - Örnek dosya adı: `2026-04-weekly.md`, `2026-04-18-dashboard-export.json`
- **`conversations/`**: Claude ile yaptığın önemli oturum özetleri (plan, karar, analiz)
  - Örnek: `2026-04-18-lighter-parity-session.md`
- **`parity-logs/`**: Bitget vs Lighter diff dumpları, PARITY-BAR + PARITY-SIG log kopyaları
  - Örnek: `2026-04-18-15m-divergence.log`

## Ingest Tetikleme

Yeni dosya attıktan sonra Claude'a:

```
HEDEF: C:\Users\atknl\Desktop\TradeAI\vault

raw/<kategori>/ altına yeni dosya ekledim. CLAUDE.md'deki INGEST Workflow'u uygula.
(Dil: TR)
```

Claude 5 maddeli özet verip onayını ister, onay verdiğinde vault'a dağıtır.

## Kural

- Raw dosyalar **immutable** — sonradan düzenleme yok, yanlışsa yeni dosya
- Büyük dosyalar OK — Claude tamamını okur, özeti `sources/`'a yazar
- Formata takılma: `.md`, `.json`, `.txt`, `.log` hepsi olur
