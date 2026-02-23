"""
Custom Strategy Template — copy this file and implement your own strategy.

All core modules are available and already run by the signal_engine:
- market_structure: BOS, CHoCH, trend (columns: swing_high, swing_low, bos, choch, trend)
- fvg_detector: Fair Value Gaps (columns: fvg, fvg_top, fvg_bottom, fvg_midpoint)
- order_block: Order Blocks (columns: ob, ob_top, ob_bottom, ob_strength)
- liquidity: Liquidity pools and sweeps (columns: sweep, sweep_price, liquidity_pool)
- session_tracker: Kill zones (columns: kill_zone, in_kill_zone, daily_bias)

How to create a new strategy:
1. Copy this file and rename it (e.g., my_strategy.py)
2. Rename the class (e.g., MyStrategy)
3. Implement analyze(), get_entry(), get_exit()
4. Update config.json: "active_strategy": "my_strategy"
"""

from typing import Optional

import pandas as pd

from strategies.base_strategy import BaseStrategy, EntrySetup


class CustomStrategyTemplate(BaseStrategy):
    name = "CustomTemplate"
    version = "0.0.1"
    required_timeframes = ["15m", "1h", "4h"]

    def get_config(self) -> dict:
        """Return your strategy's default parameters."""
        return {
            # Add your parameters here
        }

    def analyze(
        self, df_dict: dict[str, pd.DataFrame], config: dict
    ) -> Optional[dict]:
        """Run your strategy's analysis.

        Available DataFrames in df_dict:
            df_dict["4h"] — HTF with trend, swing points
            df_dict["1h"] — MTF with BOS, CHoCH, sweeps
            df_dict["15m"] — LTF with FVG, OB for entry

        All DataFrames already have core analysis columns.
        Return a dict with your analysis results, or None if no setup.
        """
        raise NotImplementedError("Implement your analysis logic here")

    def get_entry(
        self, df_dict: dict[str, pd.DataFrame], analysis: dict
    ) -> Optional[EntrySetup]:
        """Calculate entry parameters.

        Use analysis results to determine:
        - entry_price
        - stop_loss
        - take_profit levels
        - direction ('long' or 'short')
        - entry_type ('limit' or 'market')
        """
        raise NotImplementedError("Implement your entry logic here")

    def get_exit(
        self,
        df_dict: dict[str, pd.DataFrame],
        position: dict,
        analysis: dict,
    ) -> Optional[dict]:
        """Check for exit conditions.

        Return {"action": "close", "reason": "..."} to close,
        or None to keep the position open.
        """
        raise NotImplementedError("Implement your exit logic here")
