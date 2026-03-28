"""
Performance Report — generates statistics and charts from backtest results.
"""

from typing import Optional

from core.utils import get_logger
from backtest.backtester import BacktestResult

logger = get_logger(__name__)


def generate_text_report(result: BacktestResult) -> str:
    """Generate a text-based performance report."""
    lines = [
        "=" * 60,
        f"  BACKTEST REPORT — {result.strategy_name}",
        "=" * 60,
        f"  Pair:        {result.pair}",
        f"  Timeframe:   {result.timeframe}",
        f"  Period:      {result.start_date} → {result.end_date}",
        "-" * 60,
        f"  Initial:     {result.initial_balance:.2f} USDT",
        f"  Final:       {result.final_balance:.2f} USDT",
        f"  Total PnL:   {result.total_pnl:.2f} USDT ({result.total_pnl_pct:+.2f}%)",
        "-" * 60,
        f"  Total Trades: {result.total_trades}",
        f"  Wins:         {result.winning_trades}",
        f"  Losses:       {result.losing_trades}",
        f"  Win Rate:     {result.win_rate:.1f}%",
        f"  Avg R:R:      {result.avg_rr:.2f}",
        f"  Profit Factor:{result.profit_factor:.2f}",
        f"  Expectancy:   {result.expectancy_per_trade:+.2f} USDT/trade",
        "-" * 60,
        f"  Max Drawdown: {result.max_drawdown_pct:.2f}%",
        f"  Sharpe Ratio: {result.sharpe_ratio:.2f}",
        f"  Avg MAE:      {result.avg_mae_r:.2f}R",
        f"  Avg MFE:      {result.avg_mfe_r:.2f}R",
        f"  MFE Capture:  {result.avg_mfe_capture_pct:.1f}%",
    ]
    # Total funding cost
    total_funding = sum(getattr(t, "funding_cost", 0.0) for t in result.trades) if result.trades else 0.0
    if total_funding > 0:
        lines.append(f"  Funding Cost: {total_funding:.2f} USDT")
    lines.append("=" * 60)

    if result.trades:
        best = max(result.trades, key=lambda t: t.pnl)
        worst = min(result.trades, key=lambda t: t.pnl)
        lines.extend([
            f"  Best Trade:   {best.pnl:+.2f} ({best.direction} {best.exit_reason})",
            f"  Worst Trade:  {worst.pnl:+.2f} ({worst.direction} {worst.exit_reason})",
        ])

        # Exit reason breakdown
        from collections import Counter, defaultdict
        reasons = Counter(t.exit_reason for t in result.trades)
        lines.append("-" * 60)
        lines.append("  Exit Reasons:")
        for reason, count in reasons.most_common():
            reason_trades = [t for t in result.trades if t.exit_reason == reason]
            pnl_sum = sum(t.pnl for t in reason_trades)
            avg_mfe = sum(t.mfe_r for t in reason_trades) / len(reason_trades) if reason_trades else 0
            avg_cap = sum(t.mfe_capture_pct for t in reason_trades) / len(reason_trades) if reason_trades else 0
            lines.append(f"    {reason:<20} {count:>3} trades  PnL: {pnl_sum:>+8.2f}  avgMFE: {avg_mfe:.1f}R  cap: {avg_cap:.0f}%")

        # ── Concept breakdown ──
        concepts = defaultdict(list)
        for t in result.trades:
            c = getattr(t, "concept", "") or "unknown"
            concepts[c].append(t)
        if len(concepts) > 1 or (len(concepts) == 1 and list(concepts.keys())[0] != "unknown"):
            lines.append("-" * 60)
            lines.append("  Concept Breakdown:")
            lines.append(f"    {'Concept':<22} {'#':>3} {'Win':>4} {'WR':>6} {'PnL':>9} {'PF':>6} {'avgMFE':>7} {'cap%':>5}")
            for c_name in sorted(concepts.keys()):
                c_trades = concepts[c_name]
                c_wins = [t for t in c_trades if t.pnl > 0]
                c_losses = [t for t in c_trades if t.pnl <= 0]
                c_pnl = sum(t.pnl for t in c_trades)
                c_wr = len(c_wins) / len(c_trades) * 100 if c_trades else 0
                c_gross_p = sum(t.pnl for t in c_wins) if c_wins else 0
                c_gross_l = abs(sum(t.pnl for t in c_losses)) if c_losses else 0
                c_pf = c_gross_p / c_gross_l if c_gross_l > 0 else float("inf")
                c_avg_mfe = sum(t.mfe_r for t in c_trades) / len(c_trades) if c_trades else 0
                c_avg_cap = sum(t.mfe_capture_pct for t in c_trades) / len(c_trades) if c_trades else 0
                pf_str = f"{c_pf:.2f}" if c_pf < 100 else "inf"
                lines.append(f"    {c_name:<22} {len(c_trades):>3} {len(c_wins):>4} {c_wr:>5.1f}% {c_pnl:>+8.2f} {pf_str:>6} {c_avg_mfe:>6.1f}R {c_avg_cap:>4.0f}%")

        # ── Regime Breakdown ──
        regimes = defaultdict(list)
        for t in result.trades:
            r = getattr(t, "regime", "") or "unknown"
            regimes[r].append(t)
        if len(regimes) > 1 or (len(regimes) == 1 and list(regimes.keys())[0] != "unknown"):
            lines.append("-" * 60)
            lines.append("  Regime Breakdown:")
            lines.append(f"    {'Regime':<10} {'#':>3} {'Win':>4} {'WR':>6} {'PnL':>9} {'PF':>6}")
            for r_name in ["bull", "bear", "range", "unknown"]:
                if r_name not in regimes:
                    continue
                r_trades = regimes[r_name]
                r_wins = [t for t in r_trades if t.pnl > 0]
                r_losses = [t for t in r_trades if t.pnl <= 0]
                r_pnl = sum(t.pnl for t in r_trades)
                r_wr = len(r_wins) / len(r_trades) * 100 if r_trades else 0
                r_gross_p = sum(t.pnl for t in r_wins) if r_wins else 0
                r_gross_l = abs(sum(t.pnl for t in r_losses)) if r_losses else 0
                r_pf = r_gross_p / r_gross_l if r_gross_l > 0 else float("inf")
                pf_str = f"{r_pf:.2f}" if r_pf < 100 else "inf"
                lines.append(f"    {r_name:<10} {len(r_trades):>3} {len(r_wins):>4} {r_wr:>5.1f}% {r_pnl:>+8.2f} {pf_str:>6}")

        # ── BE Trap Analysis ──
        tp1_taken = [t for t in result.trades if getattr(t, "tp1_taken", False)]
        be_exits = [t for t in result.trades if t.exit_reason == "breakeven"]
        be_after_tp1 = [t for t in be_exits if getattr(t, "tp1_taken", False)]
        trailing_exits = [t for t in result.trades if t.exit_reason == "trailing_stop"]
        tp2_exits = [t for t in result.trades if t.exit_reason == "take_profit_2"]

        if tp1_taken:
            lines.append("-" * 60)
            lines.append("  Trade Lifecycle (TP1+ trades):")
            lines.append(f"    TP1 taken:       {len(tp1_taken)}/{len(result.trades)} trades")
            be_moved = [t for t in result.trades if getattr(t, "be_moved", False)]
            lines.append(f"    BE activated:    {len(be_moved)}")
            lines.append(f"    BE exits:        {len(be_exits)} (trap rate: {len(be_exits)/len(tp1_taken)*100:.0f}% of TP1)")
            lines.append(f"    Trailing exits:  {len(trailing_exits)}")
            lines.append(f"    TP2 exits:       {len(tp2_exits)}")
            avg_trail = sum(getattr(t, "trail_updates", 0) for t in tp1_taken) / len(tp1_taken) if tp1_taken else 0
            lines.append(f"    Avg trail updates: {avg_trail:.1f}")

        # ── MFE Waste by exit type ──
        mfe_trades = [t for t in result.trades if t.mfe_r > 0]
        if mfe_trades:
            lines.append("-" * 60)
            lines.append("  MFE Waste by Exit Type:")
            for reason, count in reasons.most_common():
                r_trades = [t for t in mfe_trades if t.exit_reason == reason]
                if not r_trades:
                    continue
                avg_mfe = sum(t.mfe_r for t in r_trades) / len(r_trades)
                avg_cap = sum(t.mfe_capture_pct for t in r_trades) / len(r_trades)
                avg_waste = avg_mfe * (1 - avg_cap / 100)
                lines.append(f"    {reason:<20} avgMFE={avg_mfe:.2f}R  cap={avg_cap:.0f}%  waste={avg_waste:.2f}R")

        lines.append("=" * 60)

        # ── Trade List ──
        lines.append("  TRADE LIST:")
        lines.append(f"  {'#':>3} {'Dir':>5} {'Entry':>10} {'Exit':>10} {'PnL%':>7} {'Exit Reason':<18} {'MFE':>5} {'MAE':>5} {'Cap%':>5} {'TP1':>3} {'BE':>3} {'Trail':>5} {'Concept'}")
        lines.append("  " + "-" * 110)
        for i, t in enumerate(result.trades, 1):
            tp1_flag = "Y" if getattr(t, "tp1_taken", False) else ""
            be_flag = "Y" if getattr(t, "be_moved", False) else ""
            trail_n = getattr(t, "trail_updates", 0)
            trail_str = str(trail_n) if trail_n > 0 else ""
            concept_str = getattr(t, "concept", "") or ""
            bd = getattr(t, "score_breakdown", {}) or {}
            # Collect active scoring factors (numeric values or "yes"/"aligned")
            _bd_meta = {"base", "zone_quality", "ob_strength", "zone_tf", "ote_entry", "confirm", "zone_age"}
            bd_flags = [k for k, v in bd.items()
                        if k not in _bd_meta and (isinstance(v, (int, float)) or v in ("yes", "aligned"))]
            bd_short = ",".join(bd_flags) if bd_flags else ""
            lines.append(
                f"  {i:>3} {t.direction:>5} {t.entry_price:>10.2f} {t.exit_price:>10.2f} "
                f"{t.pnl_pct:>+6.2f}% {t.exit_reason:<18} {t.mfe_r:>4.1f}R {t.mae_r:>4.1f}R {t.mfe_capture_pct:>4.0f}% "
                f"{tp1_flag:>3} {be_flag:>3} {trail_str:>5} {concept_str:<18} {bd_short}"
            )

        # ── Breakdown Factor Correlation (W/L) ──
        bd_trades = [(t, getattr(t, "score_breakdown", {}) or {}) for t in result.trades
                     if t.exit_reason not in ("end_of_data",)]
        if bd_trades:
            # Collect all active scoring factor keys (exclude metadata)
            _bd_meta_keys = {"base", "zone_quality", "ob_strength", "zone_tf", "ote_entry", "confirm", "zone_age", "rejected"}
            def _is_active(v):
                """Check if a breakdown value represents an active factor."""
                return isinstance(v, (int, float)) or v in ("yes", "aligned")
            all_keys = set()
            for _, bd in bd_trades:
                all_keys.update(k for k, v in bd.items() if k not in _bd_meta_keys and _is_active(v))
            if all_keys:
                lines.append("=" * 60)
                lines.append("  BREAKDOWN FACTOR CORRELATION:")
                lines.append(f"  {'Factor':<25} {'W':>3} {'L':>3} {'WR%':>6} {'avgPnL':>8}")
                lines.append("  " + "-" * 50)
                for key in sorted(all_keys):
                    w_count = sum(1 for t, bd in bd_trades if _is_active(bd.get(key)) and t.pnl > 0)
                    l_count = sum(1 for t, bd in bd_trades if _is_active(bd.get(key)) and t.pnl <= 0)
                    total = w_count + l_count
                    if total == 0:
                        continue
                    wr = w_count / total * 100
                    avg_pnl = sum(t.pnl_pct for t, bd in bd_trades if _is_active(bd.get(key))) / total
                    lines.append(f"  {key:<25} {w_count:>3} {l_count:>3} {wr:>5.1f}% {avg_pnl:>+7.2f}%")
                # Also show "not present" WR for each factor
                lines.append("  " + "-" * 50)
                lines.append(f"  {'Factor ABSENT':<25} {'W':>3} {'L':>3} {'WR%':>6} {'avgPnL':>8}")
                for key in sorted(all_keys):
                    w_count = sum(1 for t, bd in bd_trades if not _is_active(bd.get(key)) and t.pnl > 0)
                    l_count = sum(1 for t, bd in bd_trades if not _is_active(bd.get(key)) and t.pnl <= 0)
                    total = w_count + l_count
                    if total == 0:
                        continue
                    wr = w_count / total * 100
                    avg_pnl = sum(t.pnl_pct for t, bd in bd_trades if not _is_active(bd.get(key))) / total
                    lines.append(f"  !{key:<24} {w_count:>3} {l_count:>3} {wr:>5.1f}% {avg_pnl:>+7.2f}%")

    return "\n".join(lines)


def _exit_category(exit_reason: str) -> str:
    """Map raw exit_reason to clean category: SL / TP2 / BE / TRAIL / TIMEOUT / EOD."""
    mapping = {
        "stop_loss": "SL",
        "take_profit_2": "TP2",
        "breakeven": "BE",
        "be_exit": "BE",
        "trailing_stop": "TRAIL",
        "max_holding": "TIMEOUT",
        "end_of_data": "EOD",
    }
    return mapping.get(exit_reason, exit_reason.upper() if exit_reason else "UNKNOWN")


def export_trades_json(result: BacktestResult, output_path: str) -> str:
    """Export all trades as detailed JSON for AI review.

    Returns:
        Path to the JSON file.
    """
    import json
    from datetime import datetime

    trades_data = []
    for i, t in enumerate(result.trades, 1):
        trades_data.append({
            "trade_no": i,
            "pair": result.pair,
            "direction": t.direction,
            "concept": getattr(t, "concept", ""),
            "entry_time": t.entry_time.isoformat() if isinstance(t.entry_time, datetime) else str(t.entry_time),
            "exit_time": t.exit_time.isoformat() if isinstance(t.exit_time, datetime) else str(t.exit_time) if t.exit_time else None,
            "entry_price": round(t.entry_price, 6),
            "exit_price": round(t.exit_price, 6),
            "stop_loss": round(t.stop_loss, 6),
            "take_profit": [round(tp, 6) for tp in t.take_profit] if t.take_profit else [],
            "exit_reason": t.exit_reason,
            "pnl_pct": round(t.pnl_pct, 4),
            "pnl_usd": round(t.pnl, 2),
            "risk_reward": round(t.risk_reward, 2),
            "confidence_score": t.confidence,
            "bars_held": t.bars_held,
            "mfe_r": round(t.mfe_r, 3),
            "mae_r": round(t.mae_r, 3),
            "mfe_pct": round(t.mfe_pct, 4),
            "mae_pct": round(t.mae_pct, 4),
            "mfe_capture_pct": round(t.mfe_capture_pct, 1),
            "tp1_taken": getattr(t, "tp1_taken", False),
            "be_moved": getattr(t, "be_moved", False),
            "trail_updates": getattr(t, "trail_updates", 0),
            "bars_after_tp1": getattr(t, "bars_after_tp1", 0),
            "fees": round(t.fees, 4),
            "funding_cost": round(getattr(t, "funding_cost", 0), 4),
            "score_breakdown": getattr(t, "score_breakdown", {}),
            "confirm_bars_waited": getattr(t, "confirm_bars_waited", 0),
            "original_entry_price": round(getattr(t, "original_entry_price", 0), 6),
            "zone_timeframe": getattr(t, "zone_timeframe", ""),
            "scan_hierarchy": getattr(t, "scan_hierarchy", ""),
            "sl_pct": round(getattr(t, "sl_pct", 0.0), 4),
            "exit_category": _exit_category(t.exit_reason),
            "result": "WIN" if t.pnl > 0 else "LOSS" if t.pnl < 0 else "BE",
        })

    summary = {
        "strategy": result.strategy_name,
        "pair": result.pair,
        "timeframe": result.timeframe,
        "period": f"{result.start_date} → {result.end_date}",
        "total_trades": result.total_trades,
        "win_rate": round(result.win_rate, 1),
        "profit_factor": round(result.profit_factor, 2),
        "total_pnl_pct": round(result.total_pnl_pct, 2),
        "max_drawdown_pct": round(result.max_drawdown_pct, 2),
        "avg_rr": round(result.avg_rr, 2),
        "expectancy": round(result.expectancy_per_trade, 4),
        "sharpe_ratio": round(result.sharpe_ratio, 2),
    }

    output = {"summary": summary, "trades": trades_data}

    import os
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    logger.info("Trade details exported to %s (%d trades)", output_path, len(trades_data))
    return output_path


def generate_plotly_report(result: BacktestResult, output_html: str = "logs/backtest_report.html") -> Optional[str]:
    """Generate an interactive Plotly HTML report.

    Returns:
        Path to the HTML file, or None if Plotly is not available.
    """
    try:
        import plotly.graph_objects as go
        from plotly.subplots import make_subplots
    except ImportError:
        logger.warning("Plotly not installed. Skipping chart generation.")
        return None

    fig = make_subplots(
        rows=3,
        cols=1,
        subplot_titles=("Equity Curve", "Trade PnL", "Cumulative PnL"),
        vertical_spacing=0.08,
        row_heights=[0.4, 0.3, 0.3],
    )

    # 1. Equity Curve
    fig.add_trace(
        go.Scatter(
            y=result.equity_curve,
            mode="lines",
            name="Equity",
            line=dict(color="#2196F3", width=2),
        ),
        row=1,
        col=1,
    )

    # Initial balance line
    fig.add_hline(
        y=result.initial_balance,
        line_dash="dash",
        line_color="gray",
        row=1,
        col=1,
    )

    # 2. Trade PnL bars
    if result.trades:
        pnls = [t.pnl for t in result.trades]
        colors = ["#4CAF50" if p > 0 else "#F44336" for p in pnls]

        fig.add_trace(
            go.Bar(
                y=pnls,
                marker_color=colors,
                name="Trade PnL",
            ),
            row=2,
            col=1,
        )

        # 3. Cumulative PnL
        import numpy as np
        cum_pnl = np.cumsum(pnls)
        fig.add_trace(
            go.Scatter(
                y=cum_pnl,
                mode="lines",
                name="Cumulative PnL",
                line=dict(color="#FF9800", width=2),
                fill="tozeroy",
            ),
            row=3,
            col=1,
        )

    fig.update_layout(
        title=f"Backtest: {result.strategy_name} — {result.pair}",
        height=900,
        showlegend=True,
        template="plotly_dark",
    )

    fig.update_xaxes(title_text="Bar", row=1, col=1)
    fig.update_xaxes(title_text="Trade #", row=2, col=1)
    fig.update_xaxes(title_text="Trade #", row=3, col=1)
    fig.update_yaxes(title_text="Balance (USDT)", row=1, col=1)
    fig.update_yaxes(title_text="PnL (USDT)", row=2, col=1)
    fig.update_yaxes(title_text="Cumulative (USDT)", row=3, col=1)

    try:
        import os
        os.makedirs(os.path.dirname(output_html) or ".", exist_ok=True)
        fig.write_html(output_html)
        logger.info("Backtest report saved: %s", output_html)
        return output_html
    except Exception as e:
        logger.error("Failed to save report: %s", e)
        return None
