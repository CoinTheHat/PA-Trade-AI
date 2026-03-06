"""
Config Manager — hot-reload, validation, and Telegram config commands.

Watches config files for changes and triggers reload callbacks.
"""

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Callable, Optional

from core.utils import get_logger, load_json_config

# Load .env file if it exists (no external dependency needed)
_env_path = Path(__file__).resolve().parent.parent / ".env"
if _env_path.exists():
    with open(_env_path) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _, _val = _line.partition("=")
                _key, _val = _key.strip(), _val.strip()
                if _val and _key not in os.environ:
                    os.environ[_key] = _val

# Env → config.json mapping: ENV_VAR → dot.notation.key
_ENV_OVERLAY = {
    "TELEGRAM_BOT_TOKEN": "telegram.bot_token",
    "TELEGRAM_CHAT_ID": "telegram.chat_id",
    "AI_API_KEY": "ai.api_key",
    "GROK_API_KEY": "ai.grok_api_key",
    "DEEPSEEK_API_KEY": "ai.deepseek_api_key",
    "AI_PROVIDER": "ai.provider",
    "AI_MODEL": "ai.model",
    "AI_ENABLED": "ai.enabled",
    "FOREX_API_KEY": "markets.forex.api_key",
    "TWELVEDATA_API_KEY": "markets.forex.api_key",
}

logger = get_logger(__name__)

# Files that support hot-reload without restart
HOT_RELOAD_FILES = {
    "config/config.json",
    "config/pairs.json",
    "config/risk_config.json",
    "config/exchanges.json",
}

# Changes that require restart
RESTART_REQUIRED_KEYS = {
    "active_strategy",
    "ai.provider",
    "timeframes",
}


class ConfigManager:
    """Central configuration manager with hot-reload support."""

    def __init__(
        self,
        config_path: str = "config/config.json",
        pairs_path: str = "config/pairs.json",
        risk_path: str = "config/risk_config.json",
        exchanges_path: str = "config/exchanges.json",
    ):
        self.paths = {
            "config": config_path,
            "pairs": pairs_path,
            "risk": risk_path,
            "exchanges": exchanges_path,
        }

        self._configs: dict[str, dict] = {}
        self._mtimes: dict[str, float] = {}
        self._callbacks: dict[str, list[Callable]] = {}
        self._running = False

    def load_all(self) -> None:
        """Load all configuration files."""
        for name, path in self.paths.items():
            try:
                self._configs[name] = load_json_config(path)
                self._mtimes[name] = os.path.getmtime(path) if os.path.exists(path) else 0
                logger.debug("Config loaded: %s", name)
            except Exception as e:
                logger.error("Failed to load config %s: %s", name, e)
                self._configs[name] = {}

        # Overlay environment variables onto config
        config = self._configs.get("config", {})
        for env_key, config_path in _ENV_OVERLAY.items():
            val = os.environ.get(env_key, "")
            if not val:
                continue
            parts = config_path.split(".")
            target = config
            for part in parts[:-1]:
                if part not in target or not isinstance(target[part], dict):
                    target[part] = {}
                target = target[part]
            # chat_id is int
            if env_key == "TELEGRAM_CHAT_ID":
                try:
                    val = int(val)
                except ValueError:
                    continue
            # enabled flags are bool
            if env_key == "AI_ENABLED":
                val = val.lower() in ("true", "1", "yes")
            target[parts[-1]] = val

        logger.info("All configs loaded")

    def get(self, key: str, default=None):
        """Get a config value using dot notation.

        Examples:
            get("mode") → config.json["mode"]
            get("auto_trade.enabled") → config.json["auto_trade"]["enabled"]
            get("pairs.crypto") → pairs.json["crypto"]
            get("risk.risk_per_trade_pct") → risk_config.json["risk_per_trade_pct"]
        """
        # Determine which config file
        parts = key.split(".")

        # Check if first part matches a config name
        if parts[0] in self._configs:
            config = self._configs[parts[0]]
            remaining = parts[1:]
        else:
            # Default to main config
            config = self._configs.get("config", {})
            remaining = parts

        # Traverse nested keys
        for part in remaining:
            if isinstance(config, dict):
                config = config.get(part, default)
            else:
                return default

        return config

    def get_config(self, name: str = "config") -> dict:
        """Get a full config dict by name."""
        return self._configs.get(name, {})

    def set(self, key: str, value, save: bool = True) -> None:
        """Set a config value using dot notation.

        Args:
            key: Dot-notation key
            value: New value
            save: Whether to save to disk
        """
        parts = key.split(".")

        if parts[0] in self._configs:
            config_name = parts[0]
            remaining = parts[1:]
        else:
            config_name = "config"
            remaining = parts

        config = self._configs.get(config_name, {})

        # Navigate to parent
        current = config
        for part in remaining[:-1]:
            if part not in current or not isinstance(current[part], dict):
                current[part] = {}
            current = current[part]

        # Set value
        current[remaining[-1]] = value

        if save:
            self._save(config_name)

        logger.info("Config set: %s = %s", key, value)

    def register_callback(self, config_name: str, callback: Callable) -> None:
        """Register a callback for when a config file changes.

        Args:
            config_name: Config name ('config', 'pairs', 'risk', 'exchanges')
            callback: Callable(config_name, new_config)
        """
        if config_name not in self._callbacks:
            self._callbacks[config_name] = []
        self._callbacks[config_name].append(callback)

    async def watch_loop(self, interval: float = 10.0) -> None:
        """Watch config files for changes and trigger reloads.

        Args:
            interval: Check interval in seconds.
        """
        self._running = True
        logger.info("Config watcher started (interval=%.0fs)", interval)

        while self._running:
            for name, path in self.paths.items():
                try:
                    if not os.path.exists(path):
                        continue

                    mtime = os.path.getmtime(path)
                    if mtime > self._mtimes.get(name, 0):
                        logger.info("Config changed: %s", name)
                        old_config = dict(self._configs.get(name, {}))

                        # Reload
                        self._configs[name] = load_json_config(path)
                        self._mtimes[name] = mtime

                        # Check for restart-required changes
                        if name == "config":
                            self._check_restart_needed(old_config, self._configs[name])

                        # Trigger callbacks
                        for cb in self._callbacks.get(name, []):
                            try:
                                if asyncio.iscoroutinefunction(cb):
                                    await cb(name, self._configs[name])
                                else:
                                    cb(name, self._configs[name])
                            except Exception as e:
                                logger.error("Config callback error: %s", e)

                except Exception as e:
                    logger.error("Config watch error for %s: %s", name, e)

            await asyncio.sleep(interval)

    def stop(self) -> None:
        """Stop the config watcher."""
        self._running = False

    def validate_config(self) -> list[str]:
        """Validate all configs and return list of issues.

        Returns:
            List of validation error strings. Empty = valid.
        """
        issues = []

        config = self._configs.get("config", {})

        # Check required keys
        if not config.get("active_strategy"):
            issues.append("Missing active_strategy in config.json")

        if not config.get("timeframes"):
            issues.append("Missing timeframes in config.json")
        else:
            tf = config["timeframes"]
            for key in ("htf", "mtf", "ltf"):
                if key not in tf:
                    issues.append(f"Missing timeframes.{key} in config.json")

        # Check Telegram config
        tg = config.get("telegram", {})
        if not tg.get("bot_token"):
            issues.append("Missing telegram.bot_token (bot won't start)")
        if not tg.get("chat_id"):
            issues.append("Missing telegram.chat_id (bot won't send messages)")

        # Reject placeholder / example values
        _PLACEHOLDERS = ("YOUR_", "CHANGE_ME", "XXX", "PLACEHOLDER", "EXAMPLE")
        tg_token = str(tg.get("bot_token", "")).upper()
        if any(p in tg_token for p in _PLACEHOLDERS):
            issues.append("telegram.bot_token contains a placeholder — set real token via TELEGRAM_BOT_TOKEN env var")
        ai = config.get("ai", {})
        for key_name, env_hint in [("api_key", "AI_API_KEY"), ("grok_api_key", "GROK_API_KEY")]:
            val = str(ai.get(key_name, "")).upper()
            if val and any(p in val for p in _PLACEHOLDERS):
                issues.append(f"ai.{key_name} contains a placeholder — set via {env_hint} env var")

        # Check pairs
        pairs = self._configs.get("pairs", {})
        crypto = pairs.get("crypto", [])
        forex = pairs.get("forex", [])
        if not crypto and not forex:
            issues.append("No pairs configured in pairs.json")

        # Check risk config
        risk = self._configs.get("risk", {})
        if risk.get("risk_per_trade_pct", 0) <= 0:
            issues.append("risk_per_trade_pct must be > 0")
        if risk.get("risk_per_trade_pct", 0) > 5:
            issues.append("risk_per_trade_pct > 5% is very aggressive")

        return issues

    def add_pair(self, pair: str, market: str = "crypto") -> bool:
        """Add a trading pair.

        Args:
            pair: e.g., 'BTC/USDT' or 'EURUSD'
            market: 'crypto' or 'forex'
        """
        pairs_config = self._configs.get("pairs", {})
        pair_list = pairs_config.get(market, [])

        if pair in pair_list:
            return False

        pair_list.append(pair)
        pairs_config[market] = pair_list
        self._configs["pairs"] = pairs_config
        self._save("pairs")

        logger.info("Pair added: %s (%s)", pair, market)
        return True

    def remove_pair(self, pair: str, market: str = "crypto") -> bool:
        """Remove a trading pair."""
        pairs_config = self._configs.get("pairs", {})
        pair_list = pairs_config.get(market, [])

        if pair not in pair_list:
            return False

        pair_list.remove(pair)
        pairs_config[market] = pair_list
        self._configs["pairs"] = pairs_config
        self._save("pairs")

        logger.info("Pair removed: %s (%s)", pair, market)
        return True

    def _save(self, config_name: str) -> None:
        """Save a config to disk."""
        path = self.paths.get(config_name)
        if not path:
            return

        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._configs[config_name], f, indent=2)
            self._mtimes[config_name] = os.path.getmtime(path)
        except IOError as e:
            logger.error("Failed to save config %s: %s", config_name, e)

    def _check_restart_needed(self, old: dict, new: dict) -> None:
        """Check if config changes require a restart."""
        for key in RESTART_REQUIRED_KEYS:
            parts = key.split(".")
            old_val = old
            new_val = new

            for part in parts:
                old_val = old_val.get(part) if isinstance(old_val, dict) else None
                new_val = new_val.get(part) if isinstance(new_val, dict) else None

            if old_val != new_val:
                logger.warning(
                    "Config change '%s' requires restart: %s → %s",
                    key, old_val, new_val,
                )
