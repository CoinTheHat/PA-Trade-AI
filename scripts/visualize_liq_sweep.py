"""
Liq Sweep Reversal (SFP) Strategy Visualization
Uses local CSV data, no exchange connection needed.
"""
import sys
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def create_liq_sweep_visual(csv_path: str, output_path: str = "liq_sweep_visual"):
    df = pd.read_csv(csv_path, parse_dates=["timestamp"])
    df["atr"] = (df["high"] - df["low"]).rolling(14).mean()

    # Find a swing low followed by a sweep where the trade WINS (TP1 hit, SL not hit)
    best = None
    for i in range(30, len(df) - 50):
        window = df.iloc[max(0, i-5):i+6]
        if df["low"].iloc[i] != window["low"].min():
            continue
        swing_low = df["low"].iloc[i]

        for j in range(i + 5, min(i + 30, len(df) - 30)):
            if df["low"].iloc[j] < swing_low and df["close"].iloc[j] > swing_low:
                wick_below = swing_low - df["low"].iloc[j]
                candle_range = df["high"].iloc[j] - df["low"].iloc[j]
                if candle_range <= 0 or wick_below / candle_range < 0.15:
                    continue
                atr_val = df["atr"].iloc[j]
                if atr_val is None or np.isnan(atr_val) or atr_val <= 0:
                    continue

                # Calculate trade levels
                _entry = df["close"].iloc[j]
                _sl = df["low"].iloc[j] - atr_val * 0.3
                _risk = _entry - _sl
                if _risk <= 0:
                    continue
                _tp1 = _entry + _risk * 2.0

                # Verify: TP1 hit BEFORE SL in the next 25 bars
                hit_tp = False
                hit_sl = False
                for k in range(j + 1, min(j + 25, len(df))):
                    if df["low"].iloc[k] <= _sl:
                        hit_sl = True
                        break
                    if df["high"].iloc[k] >= _tp1:
                        hit_tp = True
                        break
                if hit_tp and not hit_sl:
                    best = {"swing_idx": i, "sweep_idx": j, "swing_low": swing_low}
                    break
        if best:
            break

    if best is None:
        print("WARN: Kazanan SFP ornegi bulunamadi, fallback kullaniliyor")
        # Fallback: en iyi post-move olan sweep
        best_score = 0
        for i in range(30, len(df) - 50):
            window = df.iloc[max(0, i-5):i+6]
            if df["low"].iloc[i] != window["low"].min():
                continue
            swing_low = df["low"].iloc[i]
            for j in range(i + 5, min(i + 30, len(df) - 30)):
                if df["low"].iloc[j] < swing_low and df["close"].iloc[j] > swing_low:
                    post_high = df["high"].iloc[j+1:min(j+20, len(df))].max()
                    post_low = df["low"].iloc[j+1:min(j+20, len(df))].min()
                    score = (post_high - df["close"].iloc[j]) - (df["close"].iloc[j] - post_low)
                    if score > best_score:
                        best_score = score
                        best = {"swing_idx": i, "sweep_idx": j, "swing_low": swing_low}
            if best and best_score > 200:
                break

    si = best["swing_idx"]
    swi = best["sweep_idx"]
    swing_low = best["swing_low"]

    chart_start = max(0, si - 10)
    chart_end = min(len(df), swi + 20)
    seg = df.iloc[chart_start:chart_end].copy().reset_index(drop=True)
    si_local = si - chart_start
    swi_local = swi - chart_start

    sweep_wick = df["low"].iloc[swi]
    sweep_close = df["close"].iloc[swi]
    atr_val = df["atr"].iloc[swi] if not np.isnan(df["atr"].iloc[swi]) else 300

    entry = sweep_close
    sl = sweep_wick - atr_val * 0.3
    risk = entry - sl
    tp1 = entry + risk * 2.0
    tp2 = entry + risk * 3.5

    # --- Build Chart ---
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.03,
        row_heights=[0.8, 0.2],
        subplot_titles=["Liq Sweep Reversal (SFP) - BTC/USDT 15m", "Volume"]
    )

    fig.add_trace(go.Candlestick(
        x=seg["timestamp"], open=seg["open"], high=seg["high"],
        low=seg["low"], close=seg["close"], name="Price",
        increasing_line_color="#26a69a", decreasing_line_color="#ef5350",
    ), row=1, col=1)

    colors = ["#26a69a" if c >= o else "#ef5350"
              for c, o in zip(seg["close"], seg["open"])]
    fig.add_trace(go.Bar(
        x=seg["timestamp"], y=seg["volume"], marker_color=colors,
        opacity=0.5, showlegend=False,
    ), row=2, col=1)

    # --- Liquidity Level (A leg) ---
    liq_start = seg["timestamp"].iloc[max(0, si_local - 3)]
    liq_end = seg["timestamp"].iloc[min(len(seg)-1, swi_local + 3)]
    fig.add_shape(type="line",
        x0=liq_start, x1=liq_end, y0=swing_low, y1=swing_low,
        line=dict(color="#FF9800", width=2, dash="dash"), row=1, col=1)
    fig.add_annotation(
        x=liq_start, y=swing_low,
        text="LIQUIDITY LEVEL (A leg)",
        showarrow=False, font=dict(color="#FF9800", size=11, family="Arial Black"),
        xanchor="left", yanchor="top", row=1, col=1)

    # A leg marker
    fig.add_annotation(
        x=seg["timestamp"].iloc[si_local], y=seg["low"].iloc[si_local],
        text="A", showarrow=True, arrowhead=2, arrowcolor="#FF9800",
        font=dict(color="#FF9800", size=14, family="Arial Black"),
        ax=0, ay=30, row=1, col=1)

    # B leg sweep
    fig.add_annotation(
        x=seg["timestamp"].iloc[swi_local], y=seg["low"].iloc[swi_local],
        text="B (SWEEP)", showarrow=True, arrowhead=2, arrowcolor="#F44336",
        font=dict(color="#F44336", size=12, family="Arial Black"),
        ax=0, ay=35, row=1, col=1)

    # Sweep zone highlight
    fig.add_shape(type="rect",
        x0=seg["timestamp"].iloc[max(0, swi_local-1)],
        x1=seg["timestamp"].iloc[min(len(seg)-1, swi_local+1)],
        y0=sweep_wick, y1=swing_low,
        fillcolor="rgba(244, 67, 54, 0.25)",
        line=dict(color="rgba(244, 67, 54, 0.6)", width=2),
        row=1, col=1)
    fig.add_annotation(
        x=seg["timestamp"].iloc[min(len(seg)-1, swi_local+1)],
        y=(sweep_wick + swing_low) / 2,
        text="SWEEP ZONE", showarrow=False,
        font=dict(color="#F44336", size=9, family="Arial Black"),
        xanchor="left", row=1, col=1)

    # Rejection arrow
    fig.add_annotation(
        x=seg["timestamp"].iloc[swi_local],
        y=seg["close"].iloc[swi_local],
        text="REJECTION", showarrow=True, arrowhead=2, arrowcolor="#FFEB3B",
        font=dict(color="#FFEB3B", size=10, family="Arial Black"),
        ax=-50, ay=-25, row=1, col=1)

    # --- Entry / SL / TP ---
    entry_time = seg["timestamp"].iloc[min(len(seg)-1, swi_local + 2)]
    end_time = seg["timestamp"].iloc[-1]

    fig.add_shape(type="line", x0=entry_time, x1=end_time, y0=entry, y1=entry,
        line=dict(color="#00E676", width=2), row=1, col=1)
    fig.add_annotation(x=end_time, y=entry,
        text=f"ENTRY @ {entry:.0f}", showarrow=False,
        font=dict(color="#00E676", size=10, family="Arial Black"),
        xanchor="left", row=1, col=1)

    fig.add_shape(type="line", x0=entry_time, x1=end_time, y0=sl, y1=sl,
        line=dict(color="#FF1744", width=2, dash="dash"), row=1, col=1)
    fig.add_annotation(x=end_time, y=sl,
        text=f"SL @ {sl:.0f}", showarrow=False,
        font=dict(color="#FF1744", size=10, family="Arial Black"),
        xanchor="left", row=1, col=1)

    fig.add_shape(type="line", x0=entry_time, x1=end_time, y0=tp1, y1=tp1,
        line=dict(color="#00BFA5", width=1.5, dash="dot"), row=1, col=1)
    fig.add_annotation(x=end_time, y=tp1,
        text=f"TP1 (2R) @ {tp1:.0f}", showarrow=False,
        font=dict(color="#00BFA5", size=9, family="Arial Black"),
        xanchor="left", row=1, col=1)

    fig.add_shape(type="line", x0=entry_time, x1=end_time, y0=tp2, y1=tp2,
        line=dict(color="#00BFA5", width=1.5, dash="dot"), row=1, col=1)
    fig.add_annotation(x=end_time, y=tp2,
        text=f"TP2 (3.5R) @ {tp2:.0f}", showarrow=False,
        font=dict(color="#00BFA5", size=9, family="Arial Black"),
        xanchor="left", row=1, col=1)

    # --- Info box ---
    fig.add_annotation(
        x=0.01, y=0.98, xref="paper", yref="paper",
        text=(
            "<b>LIQ SWEEP REVERSAL (SFP)</b><br>"
            "<span style='color:#FF9800'>--</span> Liquidity Level (A leg - swing low)<br>"
            "<span style='color:#F44336'>||</span> Sweep Zone (B leg wick below A)<br>"
            "<span style='color:#FFEB3B'>*</span> Rejection (mum govdesi A ustunde kapanir)<br>"
            "<br>"
            "<b>Kurallar:</b><br>"
            "1. A leg: Swing low = likidite havuzu<br>"
            "2. B leg: Fiyat A'nin altina wick atar (sweep)<br>"
            "3. B mumu A seviyesi ustunde KAPANIR (SFP)<br>"
            "4. Sweep sonrasi ters yone reaksiyon (min 0.3 ATR)<br>"
            "5. LTF onay: rejection/engulfing/pinbar/ltf_bos<br>"
            "6. SL: B leg wick ucu | TP: 2R ve 3.5R"
        ),
        showarrow=False, font=dict(size=10, family="Arial"),
        align="left", bgcolor="rgba(0,0,0,0.75)",
        bordercolor="rgba(255,255,255,0.2)", borderwidth=1,
        xanchor="left", yanchor="top")

    fig.update_layout(
        template="plotly_dark",
        title=dict(text="Liq Sweep Reversal (SFP): Swing Failure Pattern",
                   font=dict(size=18, color="#E0E0E0")),
        xaxis_rangeslider_visible=False, xaxis2_rangeslider_visible=False,
        height=700, width=1400, showlegend=False,
        paper_bgcolor="#121212", plot_bgcolor="#1a1a2e",
        font=dict(color="#E0E0E0"),
    )
    fig.update_xaxes(gridcolor="rgba(255,255,255,0.05)")
    fig.update_yaxes(gridcolor="rgba(255,255,255,0.05)")

    fig.write_html(f"{output_path}.html")
    try:
        fig.write_image(f"{output_path}.png", width=1400, height=700, scale=2)
        print(f"PNG saved: {output_path}.png")
    except Exception as e:
        print(f"PNG failed: {e}")
    print(f"HTML saved: {output_path}.html")


if __name__ == "__main__":
    csv = sys.argv[1] if len(sys.argv) > 1 else "data/BTC_USDT_15m_90d.csv"
    create_liq_sweep_visual(csv)
