"""Visualize a single OB Retest trade from backtest."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np
from core.signal_engine import run_core_analysis
from core.order_block import detect_order_blocks, check_ob_mitigation

# ── Trade #10 (LOSS — SL hit in 10 bars, MFE=0) ────────────────
ENTRY_TIME = pd.Timestamp("2025-12-21T22:00:00+00:00")
EXIT_TIME  = pd.Timestamp("2025-12-22T00:15:00+00:00")
DIRECTION  = "short"
ENTRY      = 88109.97
SL         = 89519.51
TP1        = 86454.94
TP2        = 84616.20
EXIT_PRICE = 89573.23
EXIT_REASON= "stop_loss"
PNL        = -107.54
PNL_PCT    = -1.72

# ── Load data ─────────────────────────────────────────────────────
df = pd.read_csv("data/BTC_USDT_15m_90d.csv", parse_dates=["timestamp"])
df = df.set_index("timestamp")
if df.index.tz is None:
    df.index = df.index.tz_localize("UTC")

# Plot window: 36h before entry → 6h after exit (enough to show OB formation)
win_start = ENTRY_TIME - pd.Timedelta(hours=36)
win_end   = EXIT_TIME + pd.Timedelta(hours=6)
plot_df = df.loc[win_start:win_end].copy()

# Run analysis for BOS/CHoCH/OB detection
run_core_analysis(plot_df)
detect_order_blocks(plot_df)
check_ob_mitigation(plot_df)

plot_df = plot_df.reset_index()
N = len(plot_df)

# Find entry/exit bar indices
entry_idx = exit_idx = None
for i, row in plot_df.iterrows():
    if entry_idx is None and row["timestamp"] >= ENTRY_TIME:
        entry_idx = i
    if exit_idx is None and row["timestamp"] >= EXIT_TIME:
        exit_idx = i

# ── Figure ────────────────────────────────────────────────────────
fig, ax = plt.subplots(figsize=(22, 11))
fig.patch.set_facecolor("#0d1117")
ax.set_facecolor("#0d1117")

# Candlesticks
for i, row in plot_df.iterrows():
    c = "#26a69a" if row["close"] >= row["open"] else "#ef5350"
    ax.plot([i, i], [row["low"], row["high"]], color=c, linewidth=0.9)
    body_bot = min(row["open"], row["close"])
    body_h = max(abs(row["close"] - row["open"]), 5)
    ax.bar(i, body_h, bottom=body_bot, width=0.55, color=c, edgecolor=c, linewidth=0.5)

# ── OB zones (detected) ──────────────────────────────────────────
ob_colors = {"bull": ("#26a69a", 0.10), "bear": ("#ef5350", 0.10)}
for i, row in plot_df.iterrows():
    ob_dir = row.get("ob", 0)
    if ob_dir == 0:
        continue
    mitigated = row.get("ob_mitigated", False)
    if mitigated:
        continue
    ob_top = row["ob_top"]
    ob_bot = row["ob_bottom"]
    color, alpha = ob_colors["bull"] if ob_dir == 1 else ob_colors["bear"]
    label = "Bull OB" if ob_dir == 1 else "Bear OB"
    # Draw zone from OB bar to end of chart
    width = N - i
    rect = mpatches.FancyBboxPatch(
        (i, ob_bot), width, ob_top - ob_bot,
        boxstyle="round,pad=0", facecolor=color, alpha=alpha,
        edgecolor=color, linewidth=1.2, linestyle="--")
    ax.add_patch(rect)
    ax.text(i + 1, ob_top + 15, f"{label} [{ob_top:.0f}-{ob_bot:.0f}]",
            fontsize=7, color=color, alpha=0.6)

# ── BOS / CHoCH annotations ──────────────────────────────────────
atr_approx = (plot_df["high"] - plot_df["low"]).mean()
offset = atr_approx * 0.3
if "bos" in plot_df.columns:
    for i, row in plot_df.iterrows():
        bos = row.get("bos", 0)
        choch = row.get("choch", 0)
        if bos == 1:
            ax.annotate("BOS↑", xy=(i, row["high"] + offset), fontsize=7,
                        color="#00e676", ha="center", fontweight="bold")
        elif bos == -1:
            ax.annotate("BOS↓", xy=(i, row["low"] - offset), fontsize=7,
                        color="#ff5252", ha="center", va="top", fontweight="bold")
        if choch == 1:
            ax.annotate("CHoCH↑", xy=(i, row["high"] + offset), fontsize=8,
                        color="#00b0ff", ha="center", fontweight="bold")
        elif choch == -1:
            ax.annotate("CHoCH↓", xy=(i, row["low"] - offset), fontsize=8,
                        color="#ff6e40", ha="center", va="top", fontweight="bold")

# ── Trade levels ──────────────────────────────────────────────────
# Entry
ax.axhline(ENTRY, color="#FFD700", linewidth=2, linestyle="--", alpha=0.9)
# SL
ax.axhline(SL, color="#ef5350", linewidth=2.5, linestyle="-", alpha=0.9)
# TP1
ax.axhline(TP1, color="#00e676", linewidth=1.5, linestyle="--", alpha=0.7)
# TP2
ax.axhline(TP2, color="#00e676", linewidth=2, linestyle="-", alpha=0.9)

# Entry marker
if entry_idx is not None:
    ax.axvline(entry_idx, color="#FFD700", linewidth=0.8, alpha=0.3, linestyle="-.")
    marker = "^" if DIRECTION == "long" else "v"
    ax.plot(entry_idx, ENTRY, marker=marker, color="#FFD700", markersize=16, zorder=6)

# Exit marker
if exit_idx is not None:
    exit_color = "#00e676" if PNL > 0 else "#ef5350"
    ax.plot(exit_idx, EXIT_PRICE, marker="*", color=exit_color, markersize=18, zorder=6)
    pnl_str = f"+${PNL:.0f}" if PNL > 0 else f"-${abs(PNL):.0f}"
    ax.annotate(f"EXIT {EXIT_PRICE:.0f}\n{EXIT_REASON}\n{pnl_str} ({PNL_PCT:+.1f}%)",
                xy=(exit_idx, EXIT_PRICE), fontsize=10, fontweight="bold",
                color=exit_color, xytext=(exit_idx + 3, EXIT_PRICE + 150),
                arrowprops=dict(arrowstyle="->", color=exit_color, lw=2))

# Level labels (right side)
risk = abs(ENTRY - SL)
tp1_rr = abs(TP1 - ENTRY) / risk
tp2_rr = abs(TP2 - ENTRY) / risk
ax.text(N - 1, ENTRY + 15, f"ENTRY {ENTRY:.0f}", fontsize=10, color="#FFD700",
        fontweight="bold", ha="right")
ax.text(N - 1, SL + 15, f"SL {SL:.0f}  (risk: ${risk:.0f})", fontsize=10,
        color="#ef5350", fontweight="bold", ha="right")
ax.text(N - 1, TP1 + 15, f"TP1 {TP1:.0f}  ({tp1_rr:.1f}R)", fontsize=9,
        color="#00e676", fontweight="bold", ha="right")
ax.text(N - 1, TP2 + 15, f"TP2 {TP2:.0f}  ({tp2_rr:.1f}R)", fontsize=9,
        color="#00e676", fontweight="bold", ha="right")

# ── Traded zone highlight ─────────────────────────────────────────
# Reconstruct the OB zone: entry = midpoint, SL = edge + 0.3*ATR buffer
approx_atr = atr_approx
if DIRECTION == "short":
    # Short: SL above zone top → zone_top = SL - 0.3*ATR, zone_bottom = 2*entry - zone_top
    zone_top_approx = SL - approx_atr * 0.3
    zone_bottom_approx = 2 * ENTRY - zone_top_approx
else:
    # Long: SL below zone bottom → zone_bottom = SL + 0.3*ATR, zone_top = 2*entry - zone_bottom
    zone_bottom_approx = SL + approx_atr * 0.3
    zone_top_approx = 2 * ENTRY - zone_bottom_approx
if entry_idx is not None:
    traded_rect = mpatches.FancyBboxPatch(
        (max(0, entry_idx - 8), zone_bottom_approx),
        min(16, N - entry_idx + 8),
        zone_top_approx - zone_bottom_approx,
        boxstyle="round,pad=0", facecolor="#FFD700", alpha=0.08,
        edgecolor="#FFD700", linewidth=2, linestyle="-")
    ax.add_patch(traded_rect)
    ax.text(entry_idx - 7, zone_top_approx + 10,
            f"TRADED ZONE [{zone_top_approx:.0f}-{zone_bottom_approx:.0f}]",
            fontsize=8, color="#FFD700", fontweight="bold")

# ── Info box ──────────────────────────────────────────────────────
info = (
    f"OB RETEST — {'LONG' if DIRECTION == 'long' else 'SHORT'}\n"
    f"Entry: {ENTRY:.2f} (zone midpoint)\n"
    f"SL: {SL:.2f}  |  Risk: ${risk:.0f}\n"
    f"TP1: {TP1:.2f} ({tp1_rr:.1f}R)  |  TP2: {TP2:.2f} ({tp2_rr:.1f}R)\n"
    f"Exit: {EXIT_PRICE:.2f} ({EXIT_REASON})\n"
    f"PnL: ${PNL:.2f} ({PNL_PCT:+.1f}%)\n"
    f"Bars held: 10  |  MFE: 0.00R  |  MAE: 1.08R"
)
ax.text(0.01, 0.98, info, transform=ax.transAxes, fontsize=10,
        verticalalignment="top", color="white", fontfamily="monospace",
        bbox=dict(boxstyle="round,pad=0.6", facecolor="#161b22",
                  edgecolor="#30363d", alpha=0.95))

# ── Axis styling ──────────────────────────────────────────────────
ax.set_title("OB Retest Trade — BTC/USDT 15m  |  LOSS -$108 (SL hit in 10 bars)",
             fontsize=14, fontweight="bold", color="white")
ax.set_ylabel("Price (USDT)", color="white", fontsize=11)
ax.tick_params(colors="white")
for s in ["bottom", "left"]:
    ax.spines[s].set_color("#30363d")
for s in ["top", "right"]:
    ax.spines[s].set_visible(False)
ax.grid(axis="y", alpha=0.1, color="white")

ticks = list(range(0, N, max(1, N // 12)))
ax.set_xticks(ticks)
ax.set_xticklabels(
    [plot_df["timestamp"].iloc[i].strftime("%m-%d %H:%M") for i in ticks],
    rotation=30, fontsize=8, color="white")

plt.tight_layout()
os.makedirs("scripts/visuals", exist_ok=True)
out = "scripts/visuals/ob_retest_trade_loss.png"
plt.savefig(out, dpi=150, facecolor=fig.get_facecolor(), bbox_inches="tight")
print(f"Saved: {out}")
plt.close()
