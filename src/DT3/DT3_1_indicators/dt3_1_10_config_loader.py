"""Load and validate the versioned formal V3.2 indicator call configuration."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import TypedDict, cast

from .dt3_1_3_repository import FORMULA_VERSION
from .dt3_1_7_runner import FormalTechnicalConfig, MACDConfig

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "indicator_parameters.json"


class MACDParameters(TypedDict):
    fast_period: int
    slow_period: int
    signal_period: int
    hist_multiplier: float
    warmup_period: int


class VolatilityParameters(TypedDict):
    period: int
    annualization_factor: float
    ddof: int


class AmountParameters(TypedDict):
    period: int
    currency: str


class ETFTechnicalParameters(TypedDict):
    return_periods: list[int]
    ma_periods: list[int]
    macd: MACDParameters
    volatility: VolatilityParameters
    drawdown_period: int
    average_amount: AmountParameters


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    return value


def load_formal_technical_config(path: Path = CONFIG_PATH) -> FormalTechnicalConfig:
    """Load current formal scoring parameters; no fallback defaults are supplied."""
    with path.open("r", encoding="utf-8") as file:
        raw = cast(dict[str, object], json.load(file))
    if raw.get("formula_version") != FORMULA_VERSION:
        raise ValueError("indicator configuration formula_version does not match implementation")
    section = cast(ETFTechnicalParameters, raw["etf_technical"])
    return_periods_raw = section["return_periods"]
    ma_periods_raw = section["ma_periods"]
    if not isinstance(return_periods_raw, list) or not isinstance(ma_periods_raw, list):
        raise ValueError("return_periods and ma_periods must be arrays")
    return_periods = tuple(_positive_int(x, "return_periods") for x in return_periods_raw)
    ma_periods = tuple(_positive_int(x, "ma_periods") for x in ma_periods_raw)
    if len(return_periods) != len(set(return_periods)) or len(ma_periods) != len(set(ma_periods)):
        raise ValueError("period arrays must not contain duplicates")
    macd_raw = section["macd"]
    vol_raw = section["volatility"]
    amount_raw = section["average_amount"]
    macd_config = MACDConfig(
        _positive_int(macd_raw["fast_period"], "macd.fast_period"),
        _positive_int(macd_raw["slow_period"], "macd.slow_period"),
        _positive_int(macd_raw["signal_period"], "macd.signal_period"),
        float(macd_raw["hist_multiplier"]),
        _positive_int(macd_raw["warmup_period"], "macd.warmup_period"),
    )
    if not math.isfinite(macd_config.hist_multiplier) or macd_config.hist_multiplier <= 0:
        raise ValueError("macd.hist_multiplier must be positive and finite")
    if macd_config.fast_period >= macd_config.slow_period:
        raise ValueError("MACD fast_period must be less than slow_period")
    if macd_config.warmup_period < macd_config.slow_period + macd_config.signal_period - 1:
        raise ValueError("MACD warmup_period is below the V3.2 initialization minimum")
    annualization = float(vol_raw["annualization_factor"])
    if not math.isfinite(annualization) or annualization <= 0:
        raise ValueError("volatility.annualization_factor must be positive and finite")
    ddof = vol_raw["ddof"]
    vol_period = _positive_int(vol_raw["period"], "volatility.period")
    if isinstance(ddof, bool) or not isinstance(ddof, int) or not 0 <= ddof < vol_period:
        raise ValueError("volatility.ddof must be an integer satisfying 0 <= ddof < period")
    currency = amount_raw["currency"]
    if not isinstance(currency, str) or not currency.strip():
        raise ValueError("average_amount.currency is required")
    return FormalTechnicalConfig(
        return_periods=return_periods,
        ma_periods=ma_periods,
        macd=macd_config,
        volatility_period=vol_period,
        annualization_factor=annualization,
        volatility_ddof=ddof,
        drawdown_period=_positive_int(section["drawdown_period"], "drawdown_period"),
        average_amount_period=_positive_int(amount_raw["period"], "average_amount.period"),
        amount_currency=currency,
    )
