"""Strict adapters for continuity, corporate-action completeness, and share-basis rules."""
from __future__ import annotations

from datetime import date
from typing import Literal, Sequence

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
    quality = validate_ohlcv_sessions(bars)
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
    quality = validate_ohlcv_sessions(bars)
    if len(bars) < period or not all(item.valid for item in quality[-period:]):
        missing = Result(None, "INSUFFICIENT", "last N exchange sessions are not all valid", min(len(bars), period))
        return {"mid": missing, "std": missing, "upper": missing, "lower": missing}
    closes = [float(bar.close) for bar, item in zip(bars, quality) if item.valid and bar.close is not None]
    return bollinger(closes, period, ma_method, band_multiplier, std_ddof)


def dividend_adjusted_prices_verified(
    bars: Sequence[OHLCBar], dividends: Sequence[DividendEvent],
    share_changes: Sequence[ShareChangeEvent], as_of: date,
    *, dividend_history_complete: bool, share_change_history_complete: bool,
) -> list[OHLCBar]:
    """Block forward adjustment unless both corporate-action histories are complete."""
    if not dividend_history_complete:
        raise ValueError("dividend event history is incomplete; adjustment blocked")
    if not share_change_history_complete:
        raise ValueError("share-change event history is incomplete; adjustment blocked")
    share_dates = {event.effective_date for event in share_changes}
    dividend_dates = {event.ex_date for event in dividends}
    if share_dates & dividend_dates:
        raise ValueError("same-day cash dividend/share change ordering and share basis must be verified before adjustment")
    return dividend_adjusted_prices(bars, dividends, share_changes, as_of)


def dividend_yield_12m_current_share_basis(
    events: Sequence[DividendEvent], share_changes: Sequence[ShareChangeEvent],
    current_price: float, as_of: date, *, dividend_history_complete: bool,
    share_change_history_complete: bool,
) -> Result:
    """Adjust each in-window distribution to the current share-unit basis before summing."""
    if not dividend_history_complete or not share_change_history_complete:
        return Result(None, "BLOCKED", "dividend/share-change history is not verified complete")
    adjusted: list[DividendEvent] = []
    for event in events:
        if event.ex_date > as_of or event.announcement_date > as_of:
            continue
        if not event.source_verified:
            return Result(None, "BLOCKED", "unverified dividend event")
        factor = 1.0
        for change in share_changes:
            if change.effective_date > event.ex_date and change.effective_date <= as_of:
                if change.announcement_date > as_of or not change.source_verified:
                    return Result(None, "BLOCKED", "unverified subsequent share change")
                if change.k <= 0:
                    return Result(None, "BLOCKED", "invalid share-change factor")
                factor *= 1.0 / change.k
        adjusted.append(DividendEvent(
            ex_date=event.ex_date,
            cash_per_unit=event.cash_per_unit * factor,
            announcement_date=event.announcement_date,
            source_verified=True,
            share_basis="current-share-basis",
        ))
    return dividend_yield_12m(adjusted, current_price, as_of, True)
