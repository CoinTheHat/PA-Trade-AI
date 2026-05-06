---
title: 2026-05 volatility regime — tier+TF tanı + CT soft fee analizi
tags: [synthesis, 2026-05, regime, tier, timeframe, fee]
date: 2026-05-06
status: active
related:
  - "[[decisions/2026-05-06-auto-trade-defensive-pause]]"
  - "[[concepts/tier_system]]"
  - "[[concepts/pnl_accounting]]"
  - "[[concepts/fvg_retrace]]"
  - "[[concepts/sweep_mss]]"
---

# 2026-05 volatility regime — tanı raporu

Bu sentez `auto-trade defensive pause` ([[decisions/2026-05-06-auto-trade-defensive-pause]]) kararının arkasındaki sayısal kanıttır. Üç boyutta tanı: tier sistemi, TF sistemi, fee-aware filtre değerlendirmesi.

**Veri kaynağı:** `tracked_signals` (live, shadow trade'leri hariç) + `filtered_signals` (near-miss outcome tracking) — 2026-05-06 itibariyle 7d / 14d / 30d pencereleri.

**Çıkarım scriptleri:**
- `scripts/_analyze_recent_pnl.py`
- `scripts/_analyze_7d_live.py` (yeni)
- `scripts/_analyze_tier_7d.py` (yeni)
- `scripts/_analyze_tf_perf.py` (yeni)

---

## 1) Tier sistemi tanısı (yön agnostik)

### 30d özet — tier hiyerarşisi sağlam
| Tier | n | TP | SL | BE | WR% | totR |
|---|---|---|---|---|---|---|
| **S** | 14 | 11 | 0 | 3 | **78.6** | **+21.75** ⭐ |
| **C** | 11 | 3 | 2 | 6 | 27.3 | +4.75 |
| **A** | 25 | 4 | 9 | 12 | 16.0 | +0.61 |
| **B** | 12 | 2 | 5 | 5 | 16.7 | -0.17 |

Tier sıralaması: **S ≫ C > A > B**. B tier zaten net negatif (mevcut filtreye [[concepts/tier_system]] göre fvg_retrace_B near-miss'te, ama breaker_block ve sweep_mss B tier'ları live alınıyor).

### 7d kontrastı — A tier bozulmuş
| Tier | n | TP | SL | BE | totR |
|---|---|---|---|---|---|
| **A** | 8 | 2 | **5** | 1 | **-1.69** |
| B | 1 | 0 | 1 | 0 | -1.00 |
| C | 4 | 1 | 2 | 1 | -0.25 |

**7d'de SL'lerin 5/8'i A tier**, hem long (DOT/APT/SUI 05-04, 05-06) hem short (AVAX 05-04). Yön agnostik bozulma → trend okuması (htf+mtf+ltf ≥2 aligned) son 1 haftada false-positive veriyor. Choppy/whipsaw regime tipik davranışı.

### Kayıp odakları (30d, en kötü combo'lar)
| Tier | Concept | Yön | n | totR | Not |
|---|---|---|---|---|---|
| A | ifvg_entry | long | 5 | **-3.73** | B→A relabel'lı (gerçekte B, [[concepts/tier_system]] kuralı) |
| C | fvg_retrace | short | 2 | -2.00 | sadece son 7d, BTC dump 05-01 |
| B | breaker_block | short | 1 | -1.00 | B genel zayıf |
| B | breaker_block | long | 6 | -0.80 | B genel zayıf |

### Kazanan combo'lar (30d, korunmasi gereken)
| Tier | Concept | Yön | n | totR |
|---|---|---|---|---|
| **S** | fvg_retrace | long | 10 | **+17.64** (9 TP) ⭐ |
| C | fvg_retrace | long | 5 | +2.56 |
| B | fvg_retrace | long | 3 | +2.36 |
| A | breaker_block | long | 3 | +2.33 |
| C | breaker_block | long | 2 | +2.07 |

> Aslan payı **S fvg_retrace LONG** (10 trade +17.64R) — tier filtresi bunu koruyor, dokunulmamalı.

---

## 2) TF (timeframe) tanısı

### Live entry-TF × zone-TF
| Pencere | tf=4h zoneTF=4h | tf=15m zoneTF=15m | tf=15m zoneTF=1h |
|---|---|---|---|
| **30d** | **+16.00R** / 17 / %58.8 ⭐ | +8.14R / 31 / %25.8 | +0.33R / 11 / %9.1 |
| 14d | -4.00R / 4 / **0%** | +0.62R / 7 / %28.6 | -0.02R / 5 |
| 7d | -3.00R / 3 / **0%** | +0.35R / 6 / %33.3 | -0.29R / 4 |

**4h kanalı paradoksu:** 30d'nin yıldızı (+16R, %58.8 WR) ama son 14 günde 4 trade 4 SL. Regime karakteri değişmiş — 4h trend artık invalidate ediliyor.

### Near-miss scan_ltf 30d (reddedilenler "alsaydık" WR'si)
| ltf | n | tp | sl | be | WR% |
|---|---|---|---|---|---|
| 15m | 1293 | 45 | 377 | 871 | **3.5** |
| 1h | 847 | 70 | 273 | 504 | 8.3 |
| **4h** | 129 | 16 | 41 | 72 | **12.4** |

### En değerli near-miss combo'lar 30d (kaçırılan fırsat sıralaması)
| ltf | concept | n | TP | WR% |
|---|---|---|---|---|
| **1h** | sweep_mss | 19 | 9 | **47.4** ⭐ |
| **4h** | breaker_block | 44 | 11 | 25.0 |
| 1h | breaker_block | 141 | 20 | 14.2 |
| 15m | sweep_mss | 132 | 14 | 10.6 |
| 1h | fvg_retrace | 410 | 28 | 6.8 |

### En zararlı combo'lar 30d (reddetmek doğru)
| ltf | concept | n | WR% |
|---|---|---|---|
| 15m | fvg_retrace | 328 | **1.8** |
| 15m | ifvg_entry | 310 | **1.9** |
| 15m | breaker_block | 197 | 3.0 |

### Kritik paradoks: yüksek-TF zone + düşük-TF entry = ZARAR
| ltf | zone_tf | n | WR% |
|---|---|---|---|
| **4h** | **1d** | 25 | **20.0** ⭐ |
| 4h | 4h | 86 | 10.5 |
| 1h | 1h | 360 | 8.3 |
| **15m** | **1h** | 109 | **1.8** |
| **15m** | **4h** | 18 | **0.0** |

> Yüksek TF zone'a 15m entry yapmak %0-1.8 WR — yapısal toxicity. Yüksek TF zone'un noise toleransı yüksek, 15m entry o noise'ı yiyor.

### 7d'de 15m'de kanama (kullanıcının "15m kısa kalıyor" hissiyatı sayısal kanıt)
- `15m × fvg_retrace × 7d`: 37 örnek **0 TP**
- `15m × ifvg_entry × 7d`: 30 örnek **0 TP**
- `15m × breaker_block × 7d`: 26 örnek **0 TP**
- Toplam: 93 örnek 0 TP

---

## 3) Counter-trend reject — fee-aware analiz

Memory'deki "counter_trend concept-aware soft" planı (21d data, +20.08R would-be LONG ct_reject) **toptan açma yanlış olur**. Fee karşı argümanı:

### Fee accounting
- Round-trip maker: %0.04
- 20x leverage → R=$20'da fee tutarı: ~$0.8 = **0.053R/trade** ([[concepts/pnl_accounting]])

### LONG ct_reject 21d concept kırılımı (fee-düşülü)
| Concept | n | avg R | net (fee düşülü) | Karar |
|---|---|---|---|---|
| **sweep_mss** | 33 | +0.487 | **+0.434** | ✅ Almaya değer |
| displacement_ob | 12 | +0.175 | +0.122 | ⚠ Marjinal, küçük sample |
| breaker_block | 34 | +0.143 | +0.090 | ⚠ Fee yer, çoğu BE |
| ifvg_entry | 24 | +0.005 | -0.048 | ❌ Net negatif |
| fvg_retrace | 57 | -0.054 | -0.107 | ❌ Kanıtlı kayıp (REJECT kalsın) |

**Sonuç:** CT soft auto-trade dönüşünde uygulanırsa, **sadece sweep_mss LONG ct → soft (-3 penalty)**. Diğerleri REJECT kalsın.

SHORT ct_reject 21d: -21.24R (filter koruyor, dokunma) — asimetri kasıtlı.

---

## 4) Net çıkarımlar

1. **Statik bir parametre değişikliği yetmez.** 3 boyutta eş zamanlı bozulma → tek panel tweak'le yetişilmez. Auto-trade pause + bekle doğru tepki.
2. **Tier hiyerarşisi 30d data ile sağlam — koruma doğru.** S fvg_retrace LONG (+17.64R/10) altın. Reactivasyon'da tier filtresi bozulmamalı.
3. **15m entry yapısal sorun.** 30d'de bile 15m fvg/ifvg/breaker WR %1.8-3 — auto açılınca **mutlaka** 15m'de bu üç concept'i near-miss'e atmak gerekecek (yüksek-TF zone + 15m entry combo özellikle).
4. **1h sweep_mss en değerli kayıp fırsat** (%47.4 near-miss WR). `_1h_trade_combos` genişletme reactivasyon'un ilk kalibrasyon adımı.
5. **CT soft cerrahi olmalı.** sweep_mss-only versiyonu uygulanabilir, toptan açma fee'yi anca karşılar.

## Reactivasyon kalibrasyon sırası (auto-trade dönerse)

1. R=$10'a düşür (önceki R=$20'ydı, [[decisions/2026-04-20-r20-scale-up]])
2. **B tier universal near-miss** (`breaker_block_B`, `sweep_mss_B`, `ifvg_entry_B` ekle)
3. **Yüksek-TF zone + 15m entry blokla** (zone_tf ∈ {1h,4h,1d} && entry_tf=15m → near-miss)
4. **`_1h_trade_combos` genişlet** (1h breaker_block + sweep_mss tüm WL pair'lere)
5. **CT soft (sweep_mss-only LONG)** uygula
6. 1 hafta gözle, sonra R=$20'a çık

Her adım ayrı commit + ayrı 24-48h gözlem.
