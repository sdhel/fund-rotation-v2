"""Versioned, parameter-explicit indicator calculations for fund-rotation V2.0."""
from .adjustment_repository import AdjustmentAuditRecord, save_adjustment_event_batch
from .config_loader import load_formal_technical_config
from .core import (
    DividendEvent, OHLCBar, Result, ShareChangeEvent,
    average_amount, atr, bias, bollinger, dividend_adjusted_prices,
    dividend_continuity, dividend_cv, dividend_yield_12m, ema_n, ema_series,
    kdj, macd, ma_n, max_drawdown, mean_n, return_n, rsi, stdev, volatility,
)
from .quality import BarQuality, validate_ohlcv_sessions
from .repository import (
    FORMULA_VERSION, IndicatorObservation, IndicatorRun,
    initialize_indicator_schema, save_indicator_batch,
)
from .runner import (
    FormalTechnicalConfig, MACDConfig, TechnicalInput, calculate_etf_technical_batch,
)
from .specialized import (
    bollinger_exchange_sessions, dividend_adjusted_prices_verified,
    dividend_yield_12m_current_share_basis, rsi_exchange_sessions,
)

__all__ = [
    "AdjustmentAuditRecord", "BarQuality", "DividendEvent", "FormalTechnicalConfig",
    "IndicatorObservation", "IndicatorRun", "MACDConfig", "OHLCBar", "Result",
    "ShareChangeEvent", "TechnicalInput", "FORMULA_VERSION", "average_amount",
    "atr", "bias", "bollinger", "bollinger_exchange_sessions",
    "calculate_etf_technical_batch", "dividend_adjusted_prices",
    "dividend_adjusted_prices_verified", "dividend_continuity", "dividend_cv",
    "dividend_yield_12m", "dividend_yield_12m_current_share_basis", "ema_n",
    "ema_series", "initialize_indicator_schema", "kdj", "load_formal_technical_config",
    "macd", "ma_n", "max_drawdown", "mean_n", "return_n", "rsi",
    "rsi_exchange_sessions", "save_adjustment_event_batch", "save_indicator_batch",
    "stdev", "validate_ohlcv_sessions", "volatility",
]
