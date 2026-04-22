---
title: Lighter vs Bitget ChatGPT Parity Audit
tags: [synthesis, lighter, audit, 2026-04]
date: 2026-04-22
status: active
related:
  - "[[decisions/2026-04-22-lighter-parity-round2]]"
  - "[[decisions/2026-04-22-lighter-bbo-fix]]"
  - "[[decisions/2026-04-20-lighter-parity-fixes]]"
---

# ChatGPT Parity Audit — Lighter vs Bitget (2026-04-22)

## Bağlam

Round 1 parity fix'ler ([[decisions/2026-04-20-lighter-parity-fixes]]) sonrası Lighter 48 saatte 0 gerçek trade üretti (2 cancelled, 1 shadow). Kullanıcı farkları derinlemesine bulmak için ChatGPT'ye file-level audit prompt'u verdi.

## Metod

- ChatGPT'ye her iki repo'ya file-system erişimi verildi
- 10 specific soru + beklenen output format (decision/config tables + hipotez sıralı sonuç)
- Kod diff + davranış farkı odaklı, cosmetic değil

## Ana Bulgular

### CRITICAL

1. **`ALL_SCAN_TFS` içinde `1w` eksik (Lighter)**
   - Round 1'de `SCAN_HIERARCHIES`'e 1w/1d/4h geri eklendi ama `ALL_SCAN_TFS` güncellenmedi
   - `scan_pair()` 1w aradığında `list(df_dict.values())[0]` (15m) silent fallback → garbage HTF trend
   - **Lighter'ın 0 tracked_signal üretmesinin en olası sebebi**
   - Fix: [[decisions/2026-04-22-lighter-parity-round2]] #1

2. **Auto-trade disabled (my doing earlier today)** — ChatGPT bunu bug olarak işaretledi ama ben kasıtlı kapatmıştım. False positive.

### HIGH

3. **`_1h_trade_pairs` / `_1h_trade_combos` Lighter'da yok**
   - Bitget 2026-04-20'de eklemişti (CL, TSLA, NVDA), Lighter'a yansıtılmamış
   - Fix: [[decisions/2026-04-22-lighter-parity-round2]] #3

### MED

4. **LimitWatcher fiyat kaynağı zayıf (Lighter)**
   - `ticker.last` = `last_trade_price` snapshot
   - Lighter `get_ticker` bid=ask=last kopyası (order_book_details'te bid/ask yok)
   - ChatGPT "TODO: fetch top-of-book" comment'ini tespit etti
   - Bu MED severity'den **CRITICAL**'e terfi etti çünkü canlı veriyle test edince SOL #3 kanıtlanmış problem:
     - Lighter OHLC Bitget ile uyumlu
     - 58 dakika fiyat zone içinde
     - Ama LimitWatcher zone touch'ı kaçırmış
   - Fix: [[decisions/2026-04-22-lighter-bbo-fix]]

### LOW

5. **Post-entry parity** — `position_manager.py` Lighter'da Bitget'teki markPrice TP1 gate + `fetch_order` verification kaldırılmış. 0 entry üretmeyen ortamda blocker değil.

## Config Farkları (ChatGPT tablosu)

| Key | Bitget | Lighter | Etki |
|-----|--------|---------|------|
| `auto_trade.enabled` | true | false (bugün) | Observation mode |
| `auto_trade.risk_r_usdt/leverage` | 20/20x | 10/10x | Sizing |
| `_1h_trade_pairs` | `["CL/USDT"]` | yok → eklendi (boş) | Parity fix |
| `_1h_trade_combos` | TSLA:sweep_mss, NVDA:ifvg_entry | yok → eklendi (boş) | Parity fix |
| `active_concepts` | 4 concept + ifvg_entry ENV | 5 concept (direct) | Env drift riski |
| `pair_filter.min_volume` | 10M | 20M | Farklı scan evreni |
| `pair_filter.max_pairs` | 40 | 100 | - |

## ChatGPT Hipotez Sıralamasının Gerçekle Karşılaştırması

| # | ChatGPT Hipotezi | Gerçek |
|---|------------------|--------|
| 1 | `auto_trade.enabled=false` | Bug değil, kasıtlı (false positive) |
| 2 | 1w/1d/4h kırık (`ALL_SCAN_TFS` 1w yok) | **DOĞRU** — fix sonrası XAU 1w setup geldi |
| 3 | 1h exception path kaldırılmış | **DOĞRU** — port edildi |
| 4 | LimitWatcher `last_trade_price` zayıf | **DOĞRU + CRITICAL** — BBO fix ile çözüldü |

ChatGPT'nin auto-trade false positive'i hariç, 3/3 teknik hipotezi doğru çıktı. Audit değerli.

## Benim Atladığım Noktalar (Round 1)

Round 1'de (2026-04-20) şu hataları yapmıştım:
- `SCAN_HIERARCHIES`'a 1w ekledim ama `ALL_SCAN_TFS`'a eklemedim (yarım iş)
- `_1h_trade_pairs` / `_1h_trade_combos`'u Bitget'e eklerken Lighter'a yansıtmayı unuttum
- `order_book_details` bid/ask'ı SDK field probe ile çözmeye çalıştım (naive defensive approach)

Hepsi ChatGPT audit'iyle gün yüzüne çıktı. Tek başıma atlamış olurdum.

## Aksiyon Alındı

- ✅ [[decisions/2026-04-22-lighter-parity-round2]] — 4 fix (commit `bd1179d`)
- ✅ [[decisions/2026-04-22-lighter-bbo-fix]] — gerçek BBO (commit `e7d31f3`)
- ✅ Detaylı LW_/TICKER_ debug logları (commit `7f0af7b`)
- ✅ Auto-trade disabled (commit `09635db`) — diagnoz tamamlanana kadar observation

## Bekleyen

- Lighter local test (yarın planıydı, artık canlı log ile çözüldü)
- Hyperliquid A/B diagnostic — Lighter fix sonrası gerekli mi tekrar değerlendir
- Lighter re-enable kriterleri: [[decisions/2026-04-22-lighter-auto-trade-off]]
