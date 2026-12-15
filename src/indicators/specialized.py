"""Strict adapters for continuity, corporate-action completeness, and share-basis rules."""
from __future__ import annotations

import calendar
from datetime import date
from math import isfinite
from typing import Literal, Mapping, Sequence

from .core import (
    DividendEvent, OHLCBar, Result, ShareChangeEvent, bollinger,
    dividend_adjusted_prices, dividend_yield_12m, rsi,
)
from .quality import validate_ohlcv_sessions


def rsi_exchange_sessions(
    bars: Sequence[OHLCBar], rsi_period: int,
    smoothing_method: Literal["SMA", "EMA", "WILDER"],
    initialization_method: str,
) -> list[Result]:
    """RSI adapter that explicitly breaks change samples across invalid exchange sessions."""
    quality = validate_ohlcv_sessions(bars, "ETF")
    closes: list[float | None] = [
        float(bar.close) if item.valid and bar.close is not None else None
        for bar, item in zip(bars, quality)
    ]
    consecutive = [item.valid for item in quality]
    return rsi(closes, rsi_period, smoothing_method, initialization_method, consecutive)


def bollinger_exchange_sessions(
    bars: Sequence[OHLCBar], period: int,
    ma_method: Literal["SMA", "EMA"], band_multiplier: float, std_ddof: int,
) -> dict[str, Result]:
    """BOLL requires the latest N exchange-session rows all to be valid."""
    if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
        raise ValueError("period must be a positive integer")
    quality = validate_ohlcv_sessions(bars, "ETF")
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
    """Block unless event histories, same-day ordering, and the P_prev/D share basis are verified."""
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
    return dividend_adjusted_prices(bars, dividends, share_changes, as_of)


def dividend_yield_12m_current_share_basis(
    events: Sequence[DividendEvent], share_changes: Sequence[ShareChangeEvent],
    current_price: float, as_of: date, *, dividend_history_complete: bool,
    share_change_history_complete: bool,
) -> Result:
    """Adjust each in-window distribution to the current share-unit basis before summing."""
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
