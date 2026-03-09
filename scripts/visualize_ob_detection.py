"""
OB Detection Visualization — How does the system find and trade Order Blocks?

This script:
1. Loads real 15m candle data
2. Runs ob_retest backtest to find actual trades
3. Runs core analysis on the trade window to show ALL detected OBs
4. Plots everything: candles, ALL OBs (15m + 1h), the traded one, entry/SL/TP, slippage

Usage:
    python scripts/visualize_ob_detection.py
    python scripts/visualize_ob_detection.py --trade 1
    python scripts/visualize_ob_detection.py --data data/ETH_USDT_15m_90d.csv --pair ETH/USDT
"""

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import argparse
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from pathlib import Path

from core.signal_engine import run_core_analysis
from core.order_block import detect_order_blocks, check_ob_mitigation
from backtest.system_backtester import build_mtf_from_ltf


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_data(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["timestamp"])
    df = df.set_index("timestamp")
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df


def find_all_obs(df: pd.DataFrame) -> list[dict]:
    """Get ALL OBs (including mitigated) for visualization."""
    obs = []
    if "ob" not in df.columns:
        return obs
    ob_vals = df["ob"].values
    ob_top = df["ob_top"].values
    ob_bot = df["ob_bottom"].values
    ob_str = df["ob_strength"].values
    ob_mit = df["ob_mitigated"].values if "ob_mitigated" in df.columns else np.zeros(len(df), dtype=bool)

    for i in range(len(df)):
        if ob_vals[i] != 0:
            obs.append({
                "idx": i,
                "time": df.index[i],
                "direction": int(ob_vals[i]),
                "top": float(ob_top[i]),
                "bottom": float(ob_bot[i]),
                "strength": float(ob_str[i]) if not np.isnan(ob_str[i]) else 0.0,
                "mitigated": bool(ob_mit[i]),
            })
    return obs


def plot_trade(ltf_df, mtf_df, trade_info, pair_name="BTC/USDT", output_path=None):
    """Plot a detailed OB retest trade visualization."""
    entry_time = trade_info["entry_time"]
    exit_time = trade_info.get("exit_time", entry_time + pd.Timedelta(hours=24))
    direction = trade_info["direction"]
    entry_price = trade_info["entry"]
    sl = trade_info["sl"]
    tp1 = trade_info["tp1"]
    tp2 = trade_info["tp2"]
    trigger = trade_info.get("trigger", "OB Retest")
    pnl = trade_info.get("pnl", 0)
    exit_price = trade_info.get("exit_price", entry_price)
    exit_reason = trade_info.get("exit_reason", "?")

    # Window: 36h before entry to 6h after exit
    window_start = entry_time - pd.Timedelta(hours=36)
    window_end = exit_time + pd.Timedelta(hours=6)

    # Run analysis on windowed LTF data
    ltf_window = ltf_df.loc[window_start:window_end].copy()
    if len(ltf_window) < 20:
        print(f"  Not enough LTF data in window ({len(ltf_window)} bars), skipping")
        return
    run_core_analysis(ltf_window)

    # Run analysis on windowed MTF data (wider window for OB detection)
    mtf_window = mtf_df.loc[window_start - pd.Timedelta(hours=48):window_end].copy()
    if len(mtf_window) > 20:
        run_core_analysis(mtf_window)
    mtf_obs = find_all_obs(mtf_window) if len(mtf_window) > 20 else []

    # LTF OBs
    ltf_obs = find_all_obs(ltf_window)

    # Reset index for plotting (x-axis = bar number)
    plot_df = ltf_window.reset_index()
    N = len(plot_df)

    # Find entry/exit bar indices
    entry_idx = None
    exit_idx = None
    for i, row in plot_df.iterrows():
        if entry_idx is None and row["timestamp"] >= entry_time:
            entry_idx = i
        if exit_idx is None and row["timestamp"] >= exit_time:
            exit_idx = i
    if entry_idx is None:
        entry_idx = N // 2
    if exit_idx is None:
        exit_idx = N - 1

    # Price range for offset calculations
    price_range = plot_df["high"].max() - plot_df["low"].min()
    y_offset = price_range * 0.004

    # ────── FIGURE ──────
    fig, ax = plt.subplots(figsize=(24, 13))
    fig.patch.set_facecolor("#0d1117")
    ax.set_facecolor("#0d1117")

    # Candlesticks
    for i, row in plot_df.iterrows():
        c = "#26a69a" if row["close"] >= row["open"] else "#ef5350"
        ax.plot([i, i], [row["low"], row["high"]], color=c, linewidth=0.8)
        body_bot = min(row["open"], row["close"])
        body_h = max(abs(row["close"] - row["open"]), price_range * 0.0005)
        ax.bar(i, body_h, bottom=body_bot, width=0.55, color=c, edgecolor=c, linewidth=0.5)

    # ── BOS / CHoCH annotations ──
    if "bos" in plot_df.columns:
        for i, row in plot_df.iterrows():
            bos = row.get("bos", 0)
            choch = row.get("choch", 0)
            if bos == 1:
                ax.annotate("BOS+", xy=(i, row["high"] + y_offset), fontsize=6,
                            color="#00e676", ha="center", fontweight="bold")
            elif bos == -1:
                ax.annotate("BOS-", xy=(i, row["low"] - y_offset), fontsize=6,
                            color="#ff5252", ha="center", va="top", fontweight="bold")
            if choch == 1:
                ax.annotate("CHoCH+", xy=(i, row["high"] + y_offset * 1.5), fontsize=7,
                            color="#00b0ff", ha="center", fontweight="bold")
            elif choch == -1:
                ax.annotate("CHoCH-", xy=(i, row["low"] - y_offset * 1.5), fontsize=7,
                            color="#ff6e40", ha="center", va="top", fontweight="bold")

    # ── Swing points ──
    if "swing_high" in plot_df.columns:
        for i, row in plot_df.iterrows():
            if row.get("swing_high", 0) == 1:
                ax.plot(i, row["high"] + y_offset * 0.5, marker="v", color="#FFD700",
                        markersize=4, zorder=4)
            if row.get("swing_low", 0) == 1:
                ax.plot(i, row["low"] - y_offset * 0.5, marker="^", color="#FFD700",
                        markersize=4, zorder=4)

    # ── 1h OBs (wider, prominent) ──
    for ob in mtf_obs:
        # Map MTF OB time to LTF bar index
        ob_start = 0
        for i, row in plot_df.iterrows():
            if row["timestamp"] >= ob["time"]:
                ob_start = i
                break

        if ob["mitigated"]:
            face_c = "#555555"
            edge_c = "#777777"
            label_prefix = "X "
            alpha_fill = 0.05
        elif ob["direction"] == 1:
            face_c = "#26a69a"
            edge_c = "#26a69a"
            label_prefix = ""
            alpha_fill = 0.10
        else:
            face_c = "#ef5350"
            edge_c = "#ef5350"
            label_prefix = ""
            alpha_fill = 0.10

        rect = mpatches.FancyBboxPatch(
            (ob_start, ob["bottom"]), N - ob_start, ob["top"] - ob["bottom"],
            boxstyle="round,pad=0", facecolor=face_c, alpha=alpha_fill,
            edgecolor=edge_c, linewidth=1.5, linestyle="--")
        ax.add_patch(rect)

        dir_str = "Bull" if ob["direction"] == 1 else "Bear"
        ax.text(ob_start + 1, ob["top"] + y_offset * 0.3,
                f"{label_prefix}1h {dir_str} OB  Q={ob['strength']:.2f}",
                fontsize=7, color=edge_c, fontweight="bold", va="bottom", alpha=0.7)

    # ── 15m OBs (narrower, subtle) ──
    for ob in ltf_obs:
        ob_start = 0
        for i, row in plot_df.iterrows():
            if row["timestamp"] >= ob["time"]:
                ob_start = i
                break

        if ob["mitigated"]:
            edge_c = "#555555"
            alpha_fill = 0.03
        elif ob["direction"] == 1:
            edge_c = "#4caf50"
            alpha_fill = 0.05
        else:
            edge_c = "#f44336"
            alpha_fill = 0.05

        rect = mpatches.FancyBboxPatch(
            (ob_start, ob["bottom"]), N - ob_start, ob["top"] - ob["bottom"],
            boxstyle="round,pad=0", facecolor=edge_c, alpha=alpha_fill,
            edgecolor=edge_c, linewidth=0.6, linestyle=":")
        ax.add_patch(rect)

    # ── TRADED ZONE: find the closest active 1h OB to entry price ──
    traded_ob = None
    min_dist = float("inf")
    for ob in mtf_obs:
        if ob["mitigated"]:
            continue
        mid = (ob["top"] + ob["bottom"]) / 2
        # Match direction
        if direction == "long" and ob["direction"] != 1:
            continue
        if direction == "short" and ob["direction"] != -1:
            continue
        dist = abs(mid - entry_price)
        if dist < min_dist:
            min_dist = dist
            traded_ob = ob

    # If no directional match, try any active OB
    if traded_ob is None:
        for ob in mtf_obs:
            if ob["mitigated"]:
                continue
            mid = (ob["top"] + ob["bottom"]) / 2
            dist = abs(mid - entry_price)
            if dist < min_dist:
                min_dist = dist
                traded_ob = ob

    if traded_ob:
        ob_start = 0
        for i, row in plot_df.iterrows():
            if row["timestamp"] >= traded_ob["time"]:
                ob_start = i
                break

        highlight_c = "#FFD700"
        rect = mpatches.FancyBboxPatch(
            (ob_start, traded_ob["bottom"]), N - ob_start,
            traded_ob["top"] - traded_ob["bottom"],
            boxstyle="round,pad=0", facecolor=highlight_c, alpha=0.12,
            edgecolor=highlight_c, linewidth=2.5, linestyle="-")
        ax.add_patch(rect)

        dir_str = "Bull" if traded_ob["direction"] == 1 else "Bear"
        ob_width = traded_ob["top"] - traded_ob["bottom"]
        width_pct = ob_width / entry_price * 100
        ax.text(ob_start + 1, traded_ob["top"] + y_offset,
                f">>> TRADED OB (1h {dir_str})  [{traded_ob['top']:.0f}-{traded_ob['bottom']:.0f}]"
                f"  Q={traded_ob['strength']:.2f}  width={ob_width:.0f} ({width_pct:.1f}%)",
                fontsize=10, color=highlight_c, fontweight="bold", va="bottom")

    # ── Trade levels ──
    ax.axhline(entry_price, color="#FFD700", linewidth=2, linestyle="--", alpha=0.9)
    ax.axhline(sl, color="#ef5350", linewidth=2.5, linestyle="-", alpha=0.9)
    ax.axhline(tp1, color="#26a69a", linewidth=1.8, linestyle="--", alpha=0.8)
    if tp2 and tp2 != tp1:
        ax.axhline(tp2, color="#00e5ff", linewidth=1.5, linestyle="--", alpha=0.7)

    # Entry marker
    if entry_idx is not None:
        ax.axvline(entry_idx, color="#FFD700", linewidth=0.6, alpha=0.2, linestyle="-.")
        marker = "^" if direction == "long" else "v"
        ax.plot(entry_idx, entry_price, marker=marker, color="#FFD700",
                markersize=16, zorder=6, markeredgecolor="white", markeredgewidth=1)

    # Exit marker
    if exit_idx is not None and exit_price:
        exit_c = "#26a69a" if pnl > 0 else "#ef5350"
        ax.plot(exit_idx, exit_price, marker="X", color=exit_c,
                markersize=16, zorder=6, markeredgecolor="white", markeredgewidth=1)
        # Exit label
        label_y_off = price_range * 0.02 * (1 if direction == "long" else -1)
        ax.annotate(f"EXIT {exit_price:.0f}\n{exit_reason}\n{pnl:+.2f}%",
                    xy=(exit_idx, exit_price), fontsize=9, fontweight="bold",
                    color=exit_c, xytext=(exit_idx + 3, exit_price + label_y_off),
                    arrowprops=dict(arrowstyle="->", color=exit_c, lw=1.5))

    # Price labels on right side
    risk = abs(entry_price - sl)
    rew1 = abs(tp1 - entry_price) if tp1 else 0
    rew2 = abs(tp2 - entry_price) if tp2 else 0
    rr1_str = f" ({rew1/risk:.1f}R)" if risk > 0 else ""
    rr2_str = f" ({rew2/risk:.1f}R)" if risk > 0 else ""

    ax.text(N + 0.5, entry_price, f"ENTRY {entry_price:.0f}", fontsize=9,
            color="#FFD700", fontweight="bold", va="center")
    ax.text(N + 0.5, sl, f"SL {sl:.0f} (risk={risk:.0f})", fontsize=9,
            color="#ef5350", fontweight="bold", va="center")
    ax.text(N + 0.5, tp1, f"TP1 {tp1:.0f}{rr1_str}", fontsize=9,
            color="#26a69a", fontweight="bold", va="center")
    if tp2 and tp2 != tp1:
        ax.text(N + 0.5, tp2, f"TP2 {tp2:.0f}{rr2_str}", fontsize=9,
                color="#00e5ff", fontweight="bold", va="center")

    # ── Info box ──
    n_ltf_obs = len([o for o in ltf_obs if not o["mitigated"]])
    n_mtf_obs = len([o for o in mtf_obs if not o["mitigated"]])
    n_ltf_mit = len([o for o in ltf_obs if o["mitigated"]])
    n_mtf_mit = len([o for o in mtf_obs if o["mitigated"]])

    info = (
        f"{'LONG' if direction == 'long' else 'SHORT'} | {trigger}\n"
        f"Entry: {entry_price:.0f}  |  Risk: {risk:.0f} ({risk/entry_price*100:.2f}%)\n"
        f"TP1: {rew1/risk:.1f}R  |  TP2: {rew2/risk:.1f}R\n"
        f"\n"
        f"Active OBs at entry:\n"
        f"  15m: {n_ltf_obs} active, {n_ltf_mit} mitigated\n"
        f"  1h : {n_mtf_obs} active, {n_mtf_mit} mitigated\n"
    )
    if traded_ob:
        ob_width = traded_ob["top"] - traded_ob["bottom"]
        info += (
            f"\nTraded OB:\n"
            f"  [{traded_ob['top']:.0f} - {traded_ob['bottom']:.0f}]"
            f"  width={ob_width:.0f} ({ob_width/entry_price*100:.1f}%)\n"
            f"  Quality={traded_ob['strength']:.3f}\n"
        )
    info += f"\nResult: {exit_reason} -> {pnl:+.2f}%"

    ax.text(0.01, 0.98, info, transform=ax.transAxes, fontsize=8,
            verticalalignment="top", color="white", fontfamily="monospace",
            bbox=dict(boxstyle="round,pad=0.6", facecolor="#161b22",
                      edgecolor="#30363d", alpha=0.95))

    # ── Axis styling ──
    ax.set_title(f"OB Retest Detection -- {pair_name}",
                 fontsize=14, fontweight="bold", color="white")
    ax.set_ylabel("Price", color="white", fontsize=11)
    ax.tick_params(colors="white")
    for s in ["bottom", "left"]:
        ax.spines[s].set_color("#30363d")
    for s in ["top", "right"]:
        ax.spines[s].set_visible(False)
    ax.grid(axis="y", alpha=0.08, color="white")

    # X-axis time labels
    ticks = list(range(0, N, max(1, N // 14)))
    ax.set_xticks(ticks)
    ax.set_xticklabels(
        [plot_df["timestamp"].iloc[i].strftime("%m-%d %H:%M") for i in ticks],
        rotation=30, fontsize=7, color="white")

    plt.tight_layout()
    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        plt.savefig(output_path, dpi=150, facecolor=fig.get_facecolor(),
                    bbox_inches="tight")
        print(f"  Saved: {output_path}")
    plt.close()
    return output_path


def main():
    parser = argparse.ArgumentParser(description="Visualize OB detection for backtest trades")
    parser.add_argument("--data", default="data/BTC_USDT_15m_90d.csv")
    parser.add_argument("--pair", default="BTC/USDT")
    parser.add_argument("--trade", type=int, default=None,
                        help="Trade number to visualize (1-based). Default: all trades.")
    args = parser.parse_args()

    print("Loading data...")
    ltf_df = load_data(args.data)
    print(f"  LTF (15m): {len(ltf_df)} bars, {ltf_df.index[0]} to {ltf_df.index[-1]}")

    # Build MTF
    df_dict = build_mtf_from_ltf(ltf_df, ltf="15m", mtf="1h", htf="4h")
    mtf_df = df_dict["1h"]
    print(f"  MTF (1h):  {len(mtf_df)} bars")

    # Run backtest to find actual trades
    print("\nRunning ob_retest backtest to find trades...")
    from backtest.pa_signal_generator import make_concept_generator
    from backtest.system_backtester import SystemBacktestConfig, SystemBacktester
    from core.utils import load_json_config

    config = load_json_config(str(PROJECT_ROOT / "config" / "config.json"))
    risk_config = load_json_config(str(PROJECT_ROOT / "config" / "risk_config.json"))
    config["timeframes"] = {"htf": "4h", "mtf": "1h", "ltf": "15m"}
    config["market_type"] = "crypto"
    config["decision_mode"] = "pa_engine"
    config["current_pair"] = args.pair
    config["_backtest_mode"] = True

    sig_gen = make_concept_generator("ob_retest")
    replay_cfg = SystemBacktestConfig(window_size=220, max_holding_candles=100, spread_bps=2.0)
    backtester = SystemBacktester(
        slippage_pct=0.05, fee_pct=0.06, initial_balance=10000,
        risk_per_trade_pct=1.0, replay_config=replay_cfg, signal_generator=sig_gen,
    )
    result = backtester.run(
        df_dict=df_dict, config=config, risk_config=risk_config,
        ai_config={"enabled": False}, pair=args.pair, result_name="PA (ob_retest)",
    )

    if not result.trades:
        print("No trades found!")
        return

    print(f"\n=== Found {len(result.trades)} trades ===")
    for i, t in enumerate(result.trades):
        pnl_emoji = "W" if t.pnl_pct > 0 else "L"
        print(f"  #{i+1}: {t.direction} @ {t.entry_price:.0f} -> {t.exit_price:.0f} "
              f"({t.pnl_pct:+.2f}%) [{t.exit_reason}] {pnl_emoji}")

    # Select which trades to visualize
    if args.trade:
        indices = [args.trade - 1]
    else:
        indices = list(range(len(result.trades)))

    pair_slug = args.pair.replace("/", "_")
    for idx in indices:
        if idx < 0 or idx >= len(result.trades):
            print(f"  Trade #{idx+1} out of range, skipping")
            continue

        t = result.trades[idx]
        print(f"\nVisualizing Trade #{idx+1}: {t.direction} @ {t.entry_price:.0f}...")

        trade_info = {
            "entry_time": t.entry_time,
            "exit_time": t.exit_time,
            "direction": t.direction,
            "entry": t.entry_price,
            "sl": t.stop_loss,
            "tp1": t.take_profit[0] if t.take_profit else t.entry_price,
            "tp2": t.take_profit[-1] if t.take_profit else t.entry_price,
            "trigger": t.strategy_name,
            "pnl": t.pnl_pct,
            "exit_price": t.exit_price,
            "exit_reason": t.exit_reason,
        }

        out_name = f"scripts/visuals/ob_detection_trade{idx+1}_{pair_slug}.png"
        plot_trade(ltf_df, mtf_df, trade_info, pair_name=args.pair, output_path=out_name)

    print(f"\nDone! {len(indices)} chart(s) generated.")


if __name__ == "__main__":
    main()
