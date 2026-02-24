from pathlib import Path

import pandas as pd
import yaml

# Project root (parent of app/).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_YAML_PATH = _PROJECT_ROOT / "config" / "config.yaml"


class _AttrDict:
    """Wrap a dict so keys are accessible as attributes (e.g. config.risk.risk_per_trade)."""

    def __init__(self, d: dict):
        for key, value in d.items():
            if isinstance(value, dict):
                setattr(self, key, _AttrDict(value))
            else:
                setattr(self, key, value)


class ConfigData:
    def __init__(self, config_file: str):
        self.config_file = config_file
        with open(config_file, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
        self.config = raw
        # Expose all params as attributes from one place
        for key, value in raw.items():
            if isinstance(value, dict):
                setattr(self, key, _AttrDict(value))
            else:
                setattr(self, key, value)

    def get_config(self):
        return self.config

config = ConfigData(str(CONFIG_YAML_PATH))


def _is_eeuu_market(market: str | None) -> bool:
    """Return True when market belongs to US exchanges."""
    raw = (market or "").strip()
    if not raw:
        return False
    normalized = raw.lower().replace("_", "").replace("-", "")
    if normalized in {"nyse", "nasdaq", "amex"}:
        return True
    if normalized in {"2", "3", "4"}:
        return True
    return False


def _backtest_threshold(
    name: str,
    default,
    currency: str | None = None,
    market: str | None = None,
):
    """Read backtest threshold from config with default if section or key is missing."""
    bt = getattr(config, "backtest", None)
    if bt is None:
        return default
    if _is_eeuu_market(market):
        eeuu_name = f"eeuu_market_{name}"
        if hasattr(bt, eeuu_name):
            return getattr(bt, eeuu_name)
    if currency and str(currency).upper() == "USD":
        usd_name = f"usd_{name}"
        if hasattr(bt, usd_name):
            return getattr(bt, usd_name)
    return getattr(bt, name, default)

def is_qualified(stats, currency: str | None = None, market: str | None = None) -> bool:
    """Return True if a single backtest result (one ticker) meets all criteria."""
    try:
        sharpe = stats["Sharpe Ratio"]
        max_dd = stats["Max. Drawdown [%]"]
        win_rate = stats["Win Rate [%]"]
        sqn = stats["SQN"]
        ret = stats["Return [%]"]
    except (TypeError, KeyError, AttributeError):
        return False
    if pd.isna(sharpe) or pd.isna(max_dd) or pd.isna(win_rate) or pd.isna(sqn) or pd.isna(ret):
        return False
    return (
        sharpe >= _backtest_threshold("sharpe_ratio_threshold", 0.8, currency, market)
        and max_dd <= _backtest_threshold("max_drawdown_threshold", 25, currency, market)
        and win_rate >= _backtest_threshold("win_rate_threshold", 25, currency, market)
        and sqn >= _backtest_threshold("sqn_threshold", 1, currency, market)
        and ret >= _backtest_threshold("return_threshold", 30, currency, market)
    )
