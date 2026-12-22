"""Strict adapters for continuity, corporate-action completeness, and share-basis rules."""
from __future__ import annotations

import calendar
from datetime import date
from math import isfinite
from typing import Literal, Mapping, Sequence

from .dt3_1_1_core import (
    DividendEvent, OHLCBar, Result, ShareChangeEvent, atr, average_amount,
    bollinger, dividend_adjusted_prices, dividend_yield_12m, kdj, macd, rsi,
    volatility,
)
from .dt3_1_2_quality import BarQuality, validate_ohlcv_sessions


def _quality(
    bars: Sequence[OHLCBar],
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> list[BarQuality]:
    return validate_ohlcv_sessions(bars, instrument_type)


def rsi_exchange_sessions(
    bars: Sequence[OHLCBar], rsi_period: int,
    smoothing_method: Literal["SMA", "EMA", "WILDER"],
    initialization_method: str,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> list[Result]:
    quality = _quality(bars, instrument_type)
    closes: list[float | None] = [
        float(bar.close) if item.valid and bar.close is not None else None
        for bar, item in zip(bars, quality)
    ]
    consecutive = [item.valid for item in quality]
    return rsi(closes, rsi_period, smoothing_method, initialization_method, consecutive)


def _valid_segments(quality: Sequence[BarQuality]) -> list[list[int]]:
    """Return contiguous runs of valid observed exchange-session rows."""
    segments: list[list[int]] = []
    for index, item in enumerate(quality):
        if not item.valid:
            continue
        if not segments or index != segments[-1][-1] + 1:
            segments.append([])
        segments[-1].append(index)
    return segments


def macd_exchange_sessions(
    bars: Sequence[OHLCBar], fast_period: int, slow_period: int,
    signal_period: int, hist_multiplier: float, warmup_period: int,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> dict[str, list[Result]]:
    """Restart MACD recursion after every invalid observed session."""
    quality = _quality(bars, instrument_type)
    result: dict[str, list[Result]] = {
        key: [Result(None, "INSUFFICIENT", "invalid exchange session") for _ in bars]
        for key in ("ema_fast", "ema_slow", "dif", "dea", "hist", "delta_hist")
    }
    for segment in _valid_segments(quality):
        closes = [float(bars[i].close) for i in segment if bars[i].close is not None]
        calculated = macd(closes, fast_period, slow_period, signal_period, hist_multiplier, warmup_period)
        for position, source_index in enumerate(segment):
            for key in result:
                result[key][source_index] = calculated[key][position]
    return result


def kdj_exchange_sessions(
    bars: Sequence[OHLCBar], rsv_period: int, k_smoothing: int,
    d_smoothing: int, initial_k: float, initial_d: float,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> dict[str, list[Result]]:
    _quality(bars, instrument_type)
    return kdj(
        bars, rsv_period, k_smoothing, d_smoothing, initial_k, initial_d,
        instrument_type,
    )


def atr_exchange_sessions(
    bars: Sequence[OHLCBar], atr_period: int,
    smoothing_method: Literal["SMA", "EMA", "WILDER"],
    initialization_method: str,
    first_tr_policy: Literal["HIGH_LOW_RANGE", "INVALID"],
    warmup_period: int,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> list[Result]:
    _quality(bars, instrument_type)
    return atr(
        bars, atr_period, smoothing_method, initialization_method,
        first_tr_policy, warmup_period, instrument_type,
    )


def volatility_exchange_sessions(
    bars: Sequence[OHLCBar], n: int, annualization_factor: float, ddof: int,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> Result:
    quality = _quality(bars, instrument_type)
    segments = _valid_segments(quality)
    latest_segment = segments[-1] if segments else []
    return volatility(
        [bars[i] for i in latest_segment], n, annualization_factor, ddof, instrument_type,
    )


def average_amount_exchange_sessions(bars: Sequence[OHLCBar], n: int) -> Result:
    quality = _quality(bars)
    segments = _valid_segments(quality)
    latest_segment = segments[-1] if segments else []
    amounts = [
        float(bars[i].amount) for i in latest_segment
        if bars[i].amount is not None
    ]
    return average_amount(amounts, n)


def bollinger_exchange_sessions(
    bars: Sequence[OHLCBar], period: int,
    ma_method: Literal["SMA", "EMA"], band_multiplier: float, std_ddof: int,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> dict[str, Result]:
    if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
        raise ValueError("period must be a positive integer")
    quality = _quality(bars, instrument_type)
    if len(bars) < period or not all(item.valid for item in quality[-period:]):
        missing = Result(None, "INSUFFICIENT", "last N exchange sessions are not all valid", min(len(bars), period))
        return {"mid": missing, "std": missing, "upper": missing, "lower": missing}
    closes = [float(bar.close) for bar, item in zip(bars, quality) if item.valid and bar.close is not None]
    return bollinger(closes, period, ma_method, band_multiplier, std_ddof)


def dividend_adjusted_prices_verified(
    bars: Sequence[OHLCBar], dividends: Sequence[DividendEvent],
    share_changes: Sequence[ShareChangeEvent], as_of: date,
    *, dividend_history_complete: bool, share_change_history_complete: bool,
    cash_share_basis_by_ex_date: Mapping[date, str],
) -> list[OHLCBar]:
    if not dividend_history_complete:
        raise ValueError("dividend event history is incomplete; adjustment blocked")
    if not share_change_history_complete:
        raise ValueError("share-change event history is incomplete; adjustment blocked")
    eligible_dividends = [e for e in dividends if e.ex_date <= as_of and e.announcement_date <= as_of]
    eligible_shares = [e for e in share_changes if e.effective_date <= as_of and e.announcement_date <= as_of]
    share_dates = {event.effective_date for event in eligible_shares}
    dividend_dates = {event.ex_date for event in eligible_dividends}
    if share_dates & dividend_dates:
        raise ValueError("same-day cash dividend/share change ordering and share basis are unverified")
    for event in eligible_dividends:
        expected_basis = cash_share_basis_by_ex_date.get(event.ex_date)
        if expected_basis is None or event.share_basis != expected_basis:
            raise ValueError("cash dividend amount is not verified on the immediately preceding close share basis")
    quality = _quality(bars)
    date_to_index = {bar.session: i for i, bar in enumerate(bars)}
    for event in eligible_dividends:
        ex_index = date_to_index.get(event.ex_date)
        if ex_index is None or ex_index == 0:
            raise ValueError("missing ex-date row or immediately preceding exchange-session row")
        if not quality[ex_index - 1].valid:
            raise ValueError("immediately preceding exchange-session OHLCV is invalid; adjustment blocked")
    return dividend_adjusted_prices(bars, dividends, share_changes, as_of)


def dividend_yield_12m_current_share_basis(
    events: Sequence[DividendEvent], share_changes: Sequence[ShareChangeEvent],
    current_price: float, as_of: date, *, dividend_history_complete: bool,
    share_change_history_complete: bool,
) -> Result:
    if not dividend_history_complete or not share_change_history_complete:
        return Result(None, "BLOCKED", "dividend/share-change history is not verified complete")
    month_index = as_of.year * 12 + as_of.month - 1 - 12
    year, month0 = divmod(month_index, 12)
    month = month0 + 1
    start = date(year, month, min(as_of.day, calendar.monthrange(year, month)[1]))
    window_events = [e for e in events if start < e.ex_date <= as_of]
    relevant_changes = [e for e in share_changes if e.effective_date <= as_of]
    adjusted: list[DividendEvent] = []
    for event in window_events:
        if not event.source_verified or event.announcement_date > as_of:
            return Result(None, "BLOCKED", "unverified or not-yet-known dividend event in window")
        factor = 1.0
        for change in relevant_changes:
            if change.effective_date == event.ex_date:
                return Result(None, "BLOCKED", "same-day dividend/share-change order is unverified")
            if event.ex_date < change.effective_date:
                if not change.source_verified or change.announcement_date > as_of:
                    return Result(None, "BLOCKED", "unverified subsequent share change")
                if not isfinite(change.k) or change.k <= 0:
                    return Result(None, "BLOCKED", "invalid share-change factor")
                factor *= 1.0 / change.k
        if not isfinite(event.cash_per_unit) or event.cash_per_unit <= 0:
            return Result(None, "BLOCKED", "invalid dividend amount")
        adjusted.append(DividendEvent(
            ex_date=event.ex_date, cash_per_unit=event.cash_per_unit * factor,
            announcement_date=event.announcement_date, source_verified=True,
            share_basis="current-share-basis",
        ))
    return dividend_yield_12m(adjusted, current_price, as_of, True)
