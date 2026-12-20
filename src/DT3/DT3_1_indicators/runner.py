"""ETF technical-indicator batch runner using explicit V3.2 parameters."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, Mapping, Sequence

from .core import (
    OHLCBar, Result, average_amount, macd, max_drawdown, return_n, ma_n, volatility,
)
from .quality import validate_ohlcv_sessions
from .repository import IndicatorObservation, IndicatorRun


@dataclass(frozen=True, slots=True)
class MACDConfig:
    fast_period: int
    slow_period: int
    signal_period: int
    hist_multiplier: float
    warmup_period: int


@dataclass(frozen=True, slots=True)
class FormalTechnicalConfig:
    return_periods: tuple[int, ...]
    ma_periods: tuple[int, ...]
    macd: MACDConfig
    volatility_period: int
    annualization_factor: float
    volatility_ddof: int
    drawdown_period: int
    average_amount_period: int
    amount_currency: str


@dataclass(frozen=True, slots=True)
class TechnicalInput:
    run: IndicatorRun
    bars: Sequence[OHLCBar]
    source_refs: Mapping[date, str]
    input_price_basis: str
    config: FormalTechnicalConfig


def _sample_dates(dates: Sequence[date], count: int) -> tuple[str | None, str | None]:
    if len(dates) < count:
        return None, dates[-1].isoformat() if dates else None
    return dates[-count].isoformat(), dates[-1].isoformat()


def _calculate_etf_technical_batch_unchecked(data: TechnicalInput) -> list[IndicatorObservation]:
    """Calculate V3.2 technical factors for every valid ETF session.

    Inputs must already pass source/calendar validation and cash-dividend plus
    share-change adjustment. All session rows, including invalid ones, remain
    present so cross-gap volatility and MACD histogram-change rules are testable.
    """
    if data.run.instrument_type != "ETF":
        raise ValueError("this runner accepts ETF inputs only")
    if data.input_price_basis != "cash-dividend-adjusted":
        raise ValueError("ETF technical indicators require the V3.2 adjusted-price input basis")
    if not data.bars:
        raise ValueError("bars are required")
    if data.run.as_of_date != data.bars[-1].session.isoformat():
        raise ValueError("run as_of_date must equal the final supplied exchange-session date")
    cfg = data.config
    for name, periods in (("return_periods", cfg.return_periods), ("ma_periods", cfg.ma_periods)):
        if len(periods) != len(set(periods)) or any(isinstance(n, bool) or not isinstance(n, int) or n <= 0 for n in periods):
            raise ValueError(f"{name} must contain unique positive integers")
    quality = validate_ohlcv_sessions(data.bars, "ETF")
    for i, item in enumerate(quality):
        if item.valid and not data.source_refs.get(data.bars[i].session):
            raise ValueError(f"missing auditable source reference for {data.bars[i].session.isoformat()}")
    valid_indices = [i for i, item in enumerate(quality) if item.valid]
    if not valid_indices:
        raise ValueError("no valid ETF trading sessions")
    valid_bars = [data.bars[i] for i in valid_indices]
    closes = [float(bar.close) for bar in valid_bars if bar.close is not None]
    amounts = [float(bar.amount) for bar in valid_bars if bar.amount is not None]
    valid_dates = [bar.session for bar in valid_bars]

    # Full-series replay preserves EMA/MACD initialization and warmup across runs.
    macd_out = macd(
        closes, cfg.macd.fast_period, cfg.macd.slow_period,
        cfg.macd.signal_period, cfg.macd.hist_multiplier, cfg.macd.warmup_period,
    )
    observations: list[IndicatorObservation] = []
    previous_valid_index: int | None = None

    for valid_position, (source_index, bar) in enumerate(zip(valid_indices, valid_bars)):
        trade_date = bar.session.isoformat()
        source_ref = data.source_refs[bar.session]
        prefix_prices = closes[:valid_position + 1]
        prefix_dates = valid_dates[:valid_position + 1]

        for period in cfg.return_periods:
            result = return_n(prefix_prices, period)
            sample_start, sample_end = _sample_dates(prefix_dates, period + 1)
            observations.append(IndicatorObservation(
                trade_date, f"return_{period}d", result, {"period": period},
                data.input_price_basis, source_ref, sample_start, sample_end, "%",
            ))
        for period in cfg.ma_periods:
            result = ma_n(prefix_prices, period)
            sample_start, sample_end = _sample_dates(prefix_dates, period)
            observations.append(IndicatorObservation(
                trade_date, f"ma{period}", result, {"period": period},
                data.input_price_basis, source_ref, sample_start, sample_end, "price",
            ))
        for key in ("ema_fast", "ema_slow", "dif", "dea", "hist", "delta_hist"):
            result = macd_out[key][valid_position]
            if key == "delta_hist" and (
                previous_valid_index is None or source_index != previous_valid_index + 1
            ):
                result = Result(None, "INSUFFICIENT", "previous exchange session has no valid MACD histogram")
            observations.append(IndicatorObservation(
                trade_date, f"macd_{key}", result,
                {
                    "fast_period": cfg.macd.fast_period,
                    "slow_period": cfg.macd.slow_period,
                    "signal_period": cfg.macd.signal_period,
                    "hist_multiplier": cfg.macd.hist_multiplier,
                    "warmup_period": cfg.macd.warmup_period,
                },
                data.input_price_basis, source_ref,
                valid_dates[0].isoformat(), trade_date, "price",
            ))

        prefix_bars = data.bars[:source_index + 1]
        vol_result = volatility(
            prefix_bars, cfg.volatility_period,
            cfg.annualization_factor, cfg.volatility_ddof,
        )
        vol_pair_starts: list[date] = []
        for j in range(1, len(prefix_bars)):
            if quality[j].valid and quality[j - 1].valid:
                vol_pair_starts.append(prefix_bars[j - 1].session)
        vol_start = (
            vol_pair_starts[-cfg.volatility_period].isoformat()
            if len(vol_pair_starts) >= cfg.volatility_period else None
        )
        observations.append(IndicatorObservation(
            trade_date, f"volatility_{cfg.volatility_period}d", vol_result,
            {"period": cfg.volatility_period, "annualization_factor": cfg.annualization_factor, "ddof": cfg.volatility_ddof},
            data.input_price_basis, source_ref, vol_start, trade_date, "%",
        ))

        mdd_result = max_drawdown(prefix_prices, cfg.drawdown_period)
        mdd_start, mdd_end = _sample_dates(prefix_dates, cfg.drawdown_period)
        observations.append(IndicatorObservation(
            trade_date, f"max_drawdown_{cfg.drawdown_period}d", mdd_result,
            {"period": cfg.drawdown_period}, data.input_price_basis,
            source_ref, mdd_start, mdd_end, "%",
        ))

        amount_result = average_amount(amounts[:valid_position + 1], cfg.average_amount_period)
        amount_start, amount_end = _sample_dates(prefix_dates, cfg.average_amount_period)
        observations.append(IndicatorObservation(
            trade_date, f"average_amount_{cfg.average_amount_period}d", amount_result,
            {"period": cfg.average_amount_period}, "raw-turnover",
            source_ref, amount_start, amount_end, cfg.amount_currency,
        ))
        previous_valid_index = source_index

    return observations


@dataclass(frozen=True, slots=True)
class IndexTechnicalConfig:
    """Price-only technical parameters for INDEX; no ETF turnover settings."""
    return_periods: tuple[int, ...]
    ma_periods: tuple[int, ...]
    macd: MACDConfig
    volatility_period: int
    annualization_factor: float
    volatility_ddof: int
    drawdown_period: int


@dataclass(frozen=True, slots=True)
class IndexTechnicalInput:
    run: IndicatorRun
    bars: Sequence[OHLCBar]
    source_refs: Mapping[date, str]
    input_price_basis: str
    config: IndexTechnicalConfig


def _calculate_index_technical_batch_unchecked(
    data: IndexTechnicalInput,
) -> list[IndicatorObservation]:
    """Calculate price-only INDEX factors after caller-side source/calendar checks.

    Unlike ETF execution, INDEX OHLC does not require volume/amount and never
    calculates ETF turnover or fund corporate-action indicators.
    """
    if data.run.instrument_type != "INDEX":
        raise ValueError("this runner accepts INDEX inputs only")
    if data.input_price_basis != "unadjusted-index-price":
        raise ValueError("INDEX technical indicators require unadjusted-index-price basis")
    if not data.bars:
        raise ValueError("bars are required")
    if data.run.as_of_date != data.bars[-1].session.isoformat():
        raise ValueError("run as_of_date must equal the final supplied exchange-session date")
    cfg = data.config
    for name, periods in (("return_periods", cfg.return_periods), ("ma_periods", cfg.ma_periods)):
        if len(periods) != len(set(periods)) or any(
            isinstance(n, bool) or not isinstance(n, int) or n <= 0 for n in periods
        ):
            raise ValueError(f"{name} must contain unique positive integers")
    quality = validate_ohlcv_sessions(data.bars, "INDEX")
    for i, item in enumerate(quality):
        if item.valid and not data.source_refs.get(data.bars[i].session):
            raise ValueError(f"missing auditable source reference for {data.bars[i].session.isoformat()}")
    valid_indices = [i for i, item in enumerate(quality) if item.valid]
    if not valid_indices:
        raise ValueError("no valid INDEX trading sessions")
    valid_bars = [data.bars[i] for i in valid_indices]
    closes = [float(bar.close) for bar in valid_bars if bar.close is not None]
    valid_dates = [bar.session for bar in valid_bars]
    macd_out = macd(
        closes, cfg.macd.fast_period, cfg.macd.slow_period,
        cfg.macd.signal_period, cfg.macd.hist_multiplier, cfg.macd.warmup_period,
    )
    observations: list[IndicatorObservation] = []
    previous_valid_index: int | None = None

    for valid_position, (source_index, bar) in enumerate(zip(valid_indices, valid_bars)):
        trade_date = bar.session.isoformat()
        source_ref = data.source_refs[bar.session]
        prefix_prices = closes[:valid_position + 1]
        prefix_dates = valid_dates[:valid_position + 1]
        for period in cfg.return_periods:
            result = return_n(prefix_prices, period)
            sample_start, sample_end = _sample_dates(prefix_dates, period + 1)
            observations.append(IndicatorObservation(
                trade_date, f"return_{period}d", result, {"period": period},
                data.input_price_basis, source_ref, sample_start, sample_end, "%",
            ))
        for period in cfg.ma_periods:
            result = ma_n(prefix_prices, period)
            sample_start, sample_end = _sample_dates(prefix_dates, period)
            observations.append(IndicatorObservation(
                trade_date, f"ma{period}", result, {"period": period},
                data.input_price_basis, source_ref, sample_start, sample_end, "index-point",
            ))
        for key in ("ema_fast", "ema_slow", "dif", "dea", "hist", "delta_hist"):
            result = macd_out[key][valid_position]
            if key == "delta_hist" and (
                previous_valid_index is None or source_index != previous_valid_index + 1
            ):
                result = Result(None, "INSUFFICIENT", "previous exchange session has no valid MACD histogram")
            observations.append(IndicatorObservation(
                trade_date, f"macd_{key}", result,
                {
                    "fast_period": cfg.macd.fast_period,
                    "slow_period": cfg.macd.slow_period,
                    "signal_period": cfg.macd.signal_period,
                    "hist_multiplier": cfg.macd.hist_multiplier,
                    "warmup_period": cfg.macd.warmup_period,
                },
                data.input_price_basis, source_ref,
                valid_dates[0].isoformat(), trade_date, "index-point",
            ))
        prefix_bars = data.bars[:source_index + 1]
        vol_result = volatility(
            prefix_bars, cfg.volatility_period,
            cfg.annualization_factor, cfg.volatility_ddof, "INDEX",
        )
        vol_pair_starts = [
            prefix_bars[j - 1].session
            for j in range(1, len(prefix_bars))
            if quality[j].valid and quality[j - 1].valid
        ]
        vol_start = (
            vol_pair_starts[-cfg.volatility_period].isoformat()
            if len(vol_pair_starts) >= cfg.volatility_period else None
        )
        observations.append(IndicatorObservation(
            trade_date, f"volatility_{cfg.volatility_period}d", vol_result,
            {"period": cfg.volatility_period, "annualization_factor": cfg.annualization_factor, "ddof": cfg.volatility_ddof},
            data.input_price_basis, source_ref, vol_start, trade_date, "%",
        ))
        mdd_result = max_drawdown(prefix_prices, cfg.drawdown_period)
        mdd_start, mdd_end = _sample_dates(prefix_dates, cfg.drawdown_period)
        observations.append(IndicatorObservation(
            trade_date, f"max_drawdown_{cfg.drawdown_period}d", mdd_result,
            {"period": cfg.drawdown_period}, data.input_price_basis,
            source_ref, mdd_start, mdd_end, "%",
        ))
        previous_valid_index = source_index
    return observations
