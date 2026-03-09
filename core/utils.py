"""
Shared utility functions for all core modules.
"""

import json
import logging
import os
import platform
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pandas as pd


REQUIRED_OHLCV_COLUMNS = ["open", "high", "low", "close", "volume"]

LOG_FORMAT = "[%(asctime)s] %(name)s %(levelname)s: %(message)s"
LOG_DIR = Path(__file__).resolve().parent.parent / "logs"


def validate_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Validate that DataFrame has required lowercase OHLCV columns.

    Raises ValueError if columns are missing or DataFrame is empty.
    Returns the DataFrame unchanged for chaining.
    """
    if df is None or df.empty:
        raise ValueError("DataFrame is empty or None")

    missing = [c for c in REQUIRED_OHLCV_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"Missing required OHLCV columns: {missing}. "
            f"Got: {list(df.columns)}"
        )
    return df


def ensure_datetime_index(df: pd.DataFrame) -> pd.DataFrame:
    """Convert index to DatetimeIndex if not already."""
    if not isinstance(df.index, pd.DatetimeIndex):
        df = df.copy()
        df.index = pd.to_datetime(df.index)
    return df


def merge_smc_result(
    original_df: pd.DataFrame,
    smc_df: pd.DataFrame,
    prefix: str,
) -> pd.DataFrame:
    """Merge smc output into the original DataFrame with snake_case column names.

    smc library returns PascalCase columns (e.g. 'FVG', 'Top', 'Bottom').
    This renames them to '{prefix}_{snake_case}' and concatenates.
    """
    renamed = {}
    for col in smc_df.columns:
        # Convert PascalCase to snake_case
        snake = ""
        for i, ch in enumerate(col):
            if ch.isupper() and i > 0:
                snake += "_"
            snake += ch.lower()
        renamed[col] = f"{prefix}_{snake}"

    smc_renamed = smc_df.rename(columns=renamed)

    # Align indexes before concat
    smc_renamed.index = original_df.index[: len(smc_renamed)]
    return pd.concat(
        [original_df, smc_renamed.reindex(original_df.index)], axis=1
    )


def get_logger(name: str) -> logging.Logger:
    """Get a configured logger with console and file output."""
    logger = logging.getLogger(name)

    if logger.handlers:
        return logger

    logger.setLevel(logging.DEBUG)

    # Console handler
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(console)

    # File handler — rotating: 10 MB max, keep 5 backups
    # On Windows use TimedRotatingFileHandler-safe approach to avoid
    # PermissionError when another process holds the log file open.
    try:
        log_file = os.environ.get("LOG_FILE", "tradeai.log")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = LOG_DIR / log_file

        if platform.system() == "Windows":
            # Windows can't rename open files. Use a non-rotating FileHandler
            # and let the file grow. Truncate manually if >50 MB on startup.
            if log_path.exists() and log_path.stat().st_size > 50 * 1024 * 1024:
                try:
                    log_path.write_text("", encoding="utf-8")
                except Exception:
                    pass
            file_handler = logging.FileHandler(
                log_path, mode="a", encoding="utf-8"
            )
        else:
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=10 * 1024 * 1024,  # 10 MB
                backupCount=5,
                encoding="utf-8",
            )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.addHandler(file_handler)
    except Exception as e:
        console.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.warning(f"Could not initialize file logging: {e}")

    return logger


def load_json_config(path: str | Path) -> dict:
    """Load a JSON config file. Falls back to env-variable generation if missing.

    For config.json: overlays environment variables onto secret fields so that
    the JSON file can safely contain empty placeholders.
    """
    path = Path(path)
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            config = json.load(f)
        # Overlay env vars onto secret fields (config.json only)
        if "config.json" in str(path) and not str(path).endswith("example.json"):
            _overlay_env_secrets(config)
        return config

    # ── Config file missing — generate from env variables ──
    generated = _generate_config_from_env(str(path))
    if generated is not None:
        return generated

    raise FileNotFoundError(f"Config file not found: {path}")


def _overlay_env_secrets(config: dict) -> None:
    """Overlay environment variables onto known secret fields in config.

    JSON file keeps empty placeholders; real secrets come from env vars.
    If the JSON already has a non-empty value AND no env var is set, the
    JSON value is preserved (backward compatible for local dev).
    """
    _overlay = [
        # (env_var, config_path as tuple of keys)
        ("TELEGRAM_BOT_TOKEN", ("telegram", "bot_token")),
        ("TELEGRAM_CHAT_ID", ("telegram", "chat_id")),
        ("AI_API_KEY", ("ai", "api_key")),
        ("GROK_API_KEY", ("ai", "grok_api_key")),
        ("TWELVEDATA_API_KEY", ("markets", "forex", "api_key")),
    ]
    for env_key, cfg_path in _overlay:
        env_val = os.environ.get(env_key)
        if not env_val:
            continue
        # Walk to parent dict
        node = config
        for key in cfg_path[:-1]:
            node = node.get(key)
            if not isinstance(node, dict):
                break
        else:
            final_key = cfg_path[-1]
            # chat_id is int
            if final_key == "chat_id":
                try:
                    env_val = int(env_val)
                except ValueError:
                    continue
            node[final_key] = env_val


def _generate_config_from_env(path: str) -> dict | None:
    """Generate config dict from environment variables when JSON files are missing.

    This enables deployment on Railway/Heroku/Docker without config files.
    """
    if "config.json" in path and not path.endswith("example.json"):
        # Main config — build from env vars
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "0")
        ai_key = os.environ.get("GROK_API_KEY", "") or os.environ.get("AI_API_KEY", "")

        if not bot_token:
            return None  # No env vars set — can't generate

        return {
            "mode": "signal_only",
            "strategy_mode": "hybrid",
            "strategy_allowlist": [
                "pa_fakey", "pa_pullback_confirmation", "pa_breakout_retest",
                "pa_fvg_continuation", "pa_qml", "po3_forex", "po3_crypto",
                "sweep_mss_fvg", "unicorn_model", "funding_rate_squeeze",
                "oi_divergence", "silver_bullet",
                "ob_fvg_confluence", "vpoc_fvg_confluence", "trend_pullback",
            ],
            "active_strategy": "sweep_mss_fvg",
            "scan_interval": 60,
            "analysis_interval": 300,
            "auto_trade": {
                "enabled": False,
                "min_confidence": 85,
                "max_leverage": 3,
                "max_amount_pct": 10,
                "allowed_pairs": ["BTC/USDT", "ETH/USDT"],
            },
            "markets": {
                "crypto": {
                    "enabled": True,
                    "default_exchange": os.environ.get("EXCHANGE_ID", "bitget"),
                },
                "forex": {
                    "enabled": bool(os.environ.get("TWELVEDATA_API_KEY")),
                    "api_key": os.environ.get("TWELVEDATA_API_KEY", ""),
                },
            },
            "timeframes": {"htf": "4h", "mtf": "1h", "ltf": "15m"},
            "telegram": {
                "bot_token": bot_token,
                "chat_id": int(chat_id),
                "approval_timeout_minutes": 30,
            },
            "ai": {
                "enabled": bool(ai_key),
                "commentary_enabled": True,
                "provider": os.environ.get("AI_PROVIDER", "grok"),
                "api_key": ai_key,
                "model": os.environ.get("AI_MODEL", "grok-4-1-fast-non-reasoning"),
                "commentary_language": "tr",
                "max_tokens": 1000,
            },
            "pair_filter": {
                "auto_fetch": True,
                "min_daily_volume_usdt": 10_000_000,
                "max_pairs": 40,
                "blacklist": [],
                "always_include": ["BTC/USDT", "ETH/USDT", "SOL/USDT"],
            },
            "confidence_threshold": 70,
        }

    if "exchanges.json" in path and not path.endswith("example.json"):
        # Exchange config — build from env vars
        api_key = os.environ.get("BITGET_API_KEY", "")
        api_secret = os.environ.get("BITGET_API_SECRET", "")
        password = os.environ.get("BITGET_PASSWORD", "")
        exchange_id = os.environ.get("EXCHANGE_ID", "bitget")

        if not api_key:
            return None

        return {
            "exchanges": {
                exchange_id: {
                    "exchange_id": exchange_id,
                    "api_key": api_key,
                    "api_secret": api_secret,
                    "password": password,
                    "sandbox": os.environ.get("EXCHANGE_SANDBOX", "false").lower() == "true",
                    "market_type": "swap",
                    "rate_limits": {"requests_per_second": 20},
                }
            }
        }

    if "pairs.json" in path:
        # Default pairs — auto_fetch will update this
        return {
            "crypto": ["BTC/USDT", "ETH/USDT", "SOL/USDT"],
            "forex": [],
        }

    if "risk_config.json" in path:
        return {
            "risk_per_trade_pct": 1.0,
            "max_open_trades": 5,
            "max_daily_loss_pct": 3.0,
            "min_risk_reward": 2.0,
            "max_correlated_trades": 2,
            "max_drawdown_pct": 10.0,
            "leverage_options": [1, 2, 3, 5, 10, 15, 20, 25, 50],
            "default_leverage": 3,
            "amount_options_pct": [5, 10, 15, 25, 50, 100],
            "trailing_stop": {
                "enabled": True,
                "breakeven_at_rr": 1.0,
                "trail_start_rr": 1.5,
                "trail_offset_pct": 0.5,
            },
        }

    return None
