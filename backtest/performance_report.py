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
        "=" * 60,
    ]

    if result.trades:
        best = max(result.trades, key=lambda t: t.pnl)
        worst = min(result.trades, key=lambda t: t.pnl)
        lines.extend([
            f"  Best Trade:   {best.pnl:+.2f} ({best.direction} {best.exit_reason})",
            f"  Worst Trade:  {worst.pnl:+.2f} ({worst.direction} {worst.exit_reason})",
            "=" * 60,
        ])

        ai_planned = [t for t in result.trades if t.ai_plan_applied]
        if ai_planned:
            ai_wins = sum(1 for t in ai_planned if t.pnl > 0)
            ai_win_rate = (ai_wins / len(ai_planned) * 100) if ai_planned else 0.0
            ai_avg_pnl = sum(t.pnl for t in ai_planned) / len(ai_planned)
            lines.extend([
                f"  AI Planned Trades: {len(ai_planned)}",
                f"  AI Plan Win Rate:  {ai_win_rate:.1f}%",
                f"  AI Plan Avg PnL:   {ai_avg_pnl:+.2f} USDT",
                "=" * 60,
            ])

    return "\n".join(lines)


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
