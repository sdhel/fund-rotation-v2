"""Versioned, parameter-explicit indicator calculations for fund-rotation V2.0."""
from .adjustment_repository import AdjustmentAuditRecord, save_adjustment_event_batch
from .config_loader import load_formal_technical_config
from .core import (
    DividendEvent, OHLCBar, Result, ShareChangeEvent,
    average_amount, atr, bias, bollinger, dividend_adjusted_prices,
    dividend_continuity, dividend_cv, dividend_yield_12m, ema_n, ema_series,
    kdj, macd, ma_n, max_drawdown, mean_n, return_n, rsi, stdev, volatility,
)
from .dividends import (
    AnnualDividendTotals, annual_dividend_totals_current_share_basis,
    dividend_continuity_verified, dividend_cv_from_verified_events,
)
from .quality import BarQuality, validate_ohlcv_sessions
from .quality_repository import (
    InputQualityRecord, initialize_quality_schema, save_input_quality_batch,
)
from .repository import (
    FORMULA_VERSION, IndicatorObservation, IndicatorRun,
    initialize_indicator_schema, save_indicator_batch,
)
from .runner import FormalTechnicalConfig, MACDConfig, TechnicalInput
from .verified_runner import calculate_etf_technical_batch_from_db
from .schema import initialize_v32_schema
from .specialized import (
    atr_exchange_sessions, average_amount_exchange_sessions,
    bollinger_exchange_sessions, dividend_adjusted_prices_verified,
    dividend_yield_12m_current_share_basis, kdj_exchange_sessions,
    macd_exchange_sessions, rsi_exchange_sessions, volatility_exchange_sessions,
)

__all__ = [
    "AdjustmentAuditRecord", "AnnualDividendTotals", "BarQuality", "DividendEvent",
    "FormalTechnicalConfig", "IndicatorObservation", "IndicatorRun", "InputQualityRecord",
    "MACDConfig", "OHLCBar", "Result", "ShareChangeEvent", "TechnicalInput",
    "FORMULA_VERSION", "annual_dividend_totals_current_share_basis", "average_amount",
    "average_amount_exchange_sessions", "atr", "atr_exchange_sessions", "bias",
    "bollinger", "bollinger_exchange_sessions", "calculate_etf_technical_batch_from_db",
    "dividend_adjusted_prices", "dividend_adjusted_prices_verified",
    "dividend_continuity", "dividend_continuity_verified", "dividend_cv",
    "dividend_cv_from_verified_events", "dividend_yield_12m",
    "dividend_yield_12m_current_share_basis", "ema_n", "ema_series",
    "initialize_indicator_schema", "initialize_quality_schema", "initialize_v32_schema",
    "kdj", "kdj_exchange_sessions", "load_formal_technical_config", "macd",
    "macd_exchange_sessions", "ma_n", "max_drawdown", "mean_n", "return_n",
    "rsi", "rsi_exchange_sessions", "save_adjustment_event_batch",
    "save_indicator_batch", "save_input_quality_batch", "stdev",
    "validate_ohlcv_sessions", "volatility", "volatility_exchange_sessions",
]
