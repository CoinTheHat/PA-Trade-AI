---
title: Reference — Original Pattern Source
tags: [meta, reference]
status: active
---

# _reference/

Kaynak: https://github.com/selmakcby/knowledge-pipeline

Bu klasör **orijinal pattern kaynağıdır** — projeye uyarlanmadan, repo'dan olduğu gibi çekilmiş halleri.

## Dosyalar

- [[_reference/SKILL.md]] — Pattern'in tam tanımı (3 katman, 3 operasyon, ham versiyon)
- [[_reference/PROMPTS.md]] — 5 hazır prompt (SETUP kontrollü/otomatik, INGEST, QUERY, LINT) with `{{PLACEHOLDER}}`'lar
- [[_reference/README.md]] — Repo'nun README'si

## Neden Var?

- **Ground truth**: Ana `CLAUDE.md`'m uyarlama, burası orijinal. Bir şey kayıp/yanlış mı diye bakılacak yer burası.
- **Gelecekte yeni vault**: Başka projede vault kurarken template olarak kullanılır.
- **Pattern güncellenirse**: Repo'dan yeniden çekip burada diff edebiliriz.

## Kullanım Farkı

Çalışma zamanında Claude Code **`vault/CLAUDE.md`** okur (ana schema, TradeAI'a özel).
Burası sadece **arşiv/referans** — runtime'da okunmaz.

## Son Çekim

- Tarih: 2026-04-18
- Repo revision: main (kayıt: HEAD, spesifik commit sabitlenmedi)
- Fetch method: `curl -sL raw.githubusercontent.com/...`

Tekrar çekmek için:
```bash
cd vault/_reference/
curl -sL https://raw.githubusercontent.com/selmakcby/knowledge-pipeline/main/PROMPTS.md -o PROMPTS.md
curl -sL https://raw.githubusercontent.com/selmakcby/knowledge-pipeline/main/SKILL.md -o SKILL.md
curl -sL https://raw.githubusercontent.com/selmakcby/knowledge-pipeline/main/README.md -o README.md
```
