"""
Risk Management module — position sizing, R:R calculation, trade validation.
Pure custom logic.
"""

from dataclasses import dataclass, field

from core.utils import get_logger

logger = get_logger(__name__)


def calc_atr_stop_loss(df, direction: str, length: int = 14, multiplier: float = 1.5) -> float:
    """Calculate Stop Loss using ATR (RMA smoothing) based on user's Pine Script.
    
    Args:
        df: DataFrame with high, low, close columns.
        direction: 'long' or 'short'.
        length: ATR period (default 14).
        multiplier: ATR multiplier (default 1.5).
        
    Returns:
        float: Calculated stop loss price.
    """
    import pandas_ta as ta
    
    if df is None or len(df) < length + 1:
        return 0.0
        
    # Calculate ATR using RMA (default for ta.atr is Wilder's smoothing / RMA)
    atr = ta.atr(df['high'], df['low'], df['close'], length=length)
    if atr is None or atr.empty:
        return 0.0
        
    current_atr = float(atr.iloc[-1])
    current_high = float(df['high'].iloc[-1])
    current_low = float(df['low'].iloc[-1])
    
    if direction == "long":
        # x2 = low - a
        return current_low - (current_atr * multiplier)
    else:
        # x = a + high
        return current_high + (current_atr * multiplier)



@dataclass
class TradeValidation:
    is_valid: bool
    rejection_reasons: list[str] = field(default_factory=list)
    position_size: float = 0.0
    risk_amount: float = 0.0
    rr_ratio: float = 0.0


def calculate_position_size(
    account_balance: float,
    risk_pct: float,
    entry_price: float,
    stop_loss: float,
    leverage: int = 1,
) -> float:
    """Calculate position size based on risk percentage and leverage.

    For crypto:
        risk_amount = balance * (risk_pct / 100)
        distance = abs(entry - sl)
        position_size = (risk_amount * leverage) / distance

    Args:
        account_balance: Total account balance in quote currency (e.g., USDT)
        risk_pct: Risk per trade as percentage (e.g., 1.0 = 1%)
        entry_price: Entry price
        stop_loss: Stop loss price
        leverage: Leverage multiplier (default 1)

    Returns:
        Position size in base currency units (crypto) or lots (forex)
    """
    if entry_price <= 0 or stop_loss <= 0:
        return 0.0

    distance = abs(entry_price - stop_loss)
    if distance == 0:
        return 0.0

    risk_amount = account_balance * (risk_pct / 100)
    position_size = (risk_amount * leverage) / distance

    logger.debug(
        "Position size: balance=%.2f risk=%.1f%% entry=%.4f sl=%.4f lev=%dx → size=%.6f",
        account_balance,
        risk_pct,
        entry_price,
        stop_loss,
        leverage,
        position_size,
    )
    return position_size


def calculate_rr(
    entry_price: float, stop_loss: float, take_profit: float
) -> float:
    """Calculate Risk:Reward ratio.

    Returns:
        R:R ratio (e.g., 2.5 means reward is 2.5x the risk).
        Returns 0.0 if risk is 0.
    """
    risk = abs(entry_price - stop_loss)
    if risk == 0:
        return 0.0
    reward = abs(take_profit - entry_price)
    return reward / risk


def calculate_liquidation_price(
    entry_price: float, leverage: int, direction: str
) -> float:
    """Estimate liquidation price for a leveraged position.

    Simplified formula (actual may vary by exchange):
        Long: liq = entry * (1 - 1/leverage)
        Short: liq = entry * (1 + 1/leverage)

    Args:
        entry_price: Entry price
        leverage: Leverage multiplier
        direction: 'long' or 'short'

    Returns:
        Estimated liquidation price
    """
    if leverage <= 0:
        return 0.0

    margin_pct = 1.0 / leverage

    if direction == "long":
        return entry_price * (1 - margin_pct * 0.9)  # 90% of margin = maintenance
    elif direction == "short":
        return entry_price * (1 + margin_pct * 0.9)
    return 0.0


def validate_trade(
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    account_balance: float,
    open_trades: int,
    daily_pnl_pct: float,
    current_drawdown_pct: float,
    risk_config: dict,
    leverage: int = 1,
) -> TradeValidation:
    """Validate a trade against risk management rules.

    Checks:
        1. R:R >= min_risk_reward
        2. open_trades < max_open_trades
        3. daily_pnl_pct > -max_daily_loss_pct
        4. current_drawdown_pct < max_drawdown_pct

    Args:
        risk_config: dict from risk_config.json

    Returns:
        TradeValidation with is_valid, rejection_reasons, and calculations.
    """
    reasons = []

    # Validate SL direction
    direction = "long" if take_profit > entry_price else "short"
    if direction == "long" and stop_loss >= entry_price:
        reasons.append(f"Long trade SL ({stop_loss:.4f}) must be below entry ({entry_price:.4f})")
    elif direction == "short" and stop_loss <= entry_price:
        reasons.append(f"Short trade SL ({stop_loss:.4f}) must be above entry ({entry_price:.4f})")

    # Calculate R:R
    rr = calculate_rr(entry_price, stop_loss, take_profit)

    # Check minimum R:R
    min_rr = risk_config.get("min_risk_reward", 2.0)
    if rr < min_rr:
        reasons.append(f"R:R {rr:.2f} below minimum {min_rr:.1f}")

    # Check max open trades
    max_open = risk_config.get("max_open_trades", 5)
    if open_trades >= max_open:
        reasons.append(f"Max open trades reached ({open_trades}/{max_open})")

    # Check daily loss limit
    max_daily_loss = risk_config.get("max_daily_loss_pct", 3.0)
    if daily_pnl_pct <= -max_daily_loss:
        reasons.append(
            f"Daily loss limit reached ({daily_pnl_pct:.2f}% / -{max_daily_loss}%)"
        )

    # Check max drawdown
    max_dd = risk_config.get("max_drawdown_pct", 10.0)
    if current_drawdown_pct >= max_dd:
        reasons.append(
            f"Max drawdown reached ({current_drawdown_pct:.2f}% / {max_dd}%)"
        )

    # Calculate position size
    risk_pct = risk_config.get("risk_per_trade_pct", 1.0)
    pos_size = calculate_position_size(
        account_balance, risk_pct, entry_price, stop_loss, leverage
    )
    risk_amount = account_balance * (risk_pct / 100)

    is_valid = len(reasons) == 0

    validation = TradeValidation(
        is_valid=is_valid,
        rejection_reasons=reasons,
        position_size=pos_size,
        risk_amount=risk_amount,
        rr_ratio=rr,
    )

    if not is_valid:
        logger.warning("Trade validation failed: %s", "; ".join(reasons))
    else:
        logger.debug("Trade validation passed: R:R=%.2f size=%.6f", rr, pos_size)

    return validation


def get_portfolio_risk(
    open_positions: list[dict], account_balance: float
) -> dict:
    """Calculate aggregate portfolio risk from open positions.

    Each position dict should have: entry_price, stop_loss, size

    Returns:
        {
            total_risk_pct: float,
            position_count: int,
            largest_risk_pct: float,
            avg_risk_pct: float,
            remaining_risk_budget_pct: float
        }
    """
    if not open_positions or account_balance <= 0:
        return {
            "total_risk_pct": 0.0,
            "position_count": 0,
            "largest_risk_pct": 0.0,
            "avg_risk_pct": 0.0,
            "remaining_risk_budget_pct": 100.0,
        }

    risks = []
    for pos in open_positions:
        entry = pos.get("entry_price", 0)
        sl = pos.get("stop_loss", 0)
        size = pos.get("size", 0)
        if entry > 0 and sl > 0 and size > 0:
            risk_per_unit = abs(entry - sl)
            total_risk = risk_per_unit * size
            risk_pct = (total_risk / account_balance) * 100
            risks.append(risk_pct)

    total_risk = sum(risks)
    count = len(risks)

    return {
        "total_risk_pct": round(total_risk, 2),
        "position_count": count,
        "largest_risk_pct": round(max(risks), 2) if risks else 0.0,
        "avg_risk_pct": round(total_risk / count, 2) if count > 0 else 0.0,
        "remaining_risk_budget_pct": round(max(0, 100 - total_risk), 2),
    }
