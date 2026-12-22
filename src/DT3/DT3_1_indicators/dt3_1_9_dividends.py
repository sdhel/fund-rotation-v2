"""Verified annual dividend aggregates and continuity helpers for V3.2."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Sequence

from .dt3_1_1_core import DividendEvent, Result, ShareChangeEvent, dividend_continuity, dividend_cv


@dataclass(frozen=True, slots=True)
class AnnualDividendTotals:
    years: tuple[int, int, int]
    totals: tuple[float, float, float] | None
    status: str
    reason: str | None = None


def _current_share_amount(
    event: DividendEvent, share_changes: Sequence[ShareChangeEvent], as_of: date,
) -> float:
    if not event.source_verified or event.announcement_date > as_of:
        raise ValueError("unverified or not-yet-known dividend event")
    if not isfinite(event.cash_per_unit) or event.cash_per_unit <= 0:
        raise ValueError("cash dividend amount must be positive and finite")
    factor = 1.0
    for change in share_changes:
        if change.effective_date == event.ex_date and change.effective_date <= as_of:
            raise ValueError("same-day cash dividend/share-change order is unverified")
        if event.ex_date < change.effective_date <= as_of:
            if not change.source_verified or change.announcement_date > as_of:
                raise ValueError("unverified subsequent share-change event")
            if not isfinite(change.k) or change.k <= 0:
                raise ValueError("share-change k must be positive and finite")
            factor *= 1.0 / change.k
    return event.cash_per_unit * factor


def annual_dividend_totals_current_share_basis(
    events: Sequence[DividendEvent], share_changes: Sequence[ShareChangeEvent],
    as_of: date, complete_years: set[int], *,
    dividend_history_complete: bool, share_change_history_complete: bool,
) -> AnnualDividendTotals:
    """Return the last three complete calendar-year totals on the current share basis."""
    years = (as_of.year - 3, as_of.year - 2, as_of.year - 1)
    if not dividend_history_complete or not share_change_history_complete:
        return AnnualDividendTotals(years, None, "BLOCKED", "dividend/share-change history incomplete")
    if not set(years).issubset(complete_years):
        return AnnualDividendTotals(years, None, "BLOCKED", "three complete calendar years not verified")
    totals = {year: 0.0 for year in years}
    for event in events:
        if event.ex_date.year in totals and event.ex_date < date(as_of.year, 1, 1):
            try:
                totals[event.ex_date.year] += _current_share_amount(event, share_changes, as_of)
            except ValueError as exc:
                return AnnualDividendTotals(years, None, "BLOCKED", str(exc))
    return AnnualDividendTotals(years, tuple(totals[y] for y in years), "VALID")


def dividend_cv_from_verified_events(
    events: Sequence[DividendEvent], share_changes: Sequence[ShareChangeEvent],
    as_of: date, complete_years: set[int], *,
    dividend_history_complete: bool, share_change_history_complete: bool,
) -> Result:
    annual = annual_dividend_totals_current_share_basis(
        events, share_changes, as_of, complete_years,
        dividend_history_complete=dividend_history_complete,
        share_change_history_complete=share_change_history_complete,
    )
    if annual.totals is None:
        return Result(None, "BLOCKED", annual.reason)
    return dividend_cv(annual.totals, True)


def dividend_continuity_verified(
    events: Sequence[DividendEvent], complete_years: set[int], as_of: date,
    *, dividend_history_complete: bool,
) -> Result:
    if not dividend_history_complete:
        return Result(None, "BLOCKED", "three-year dividend history is not verified complete")
    required = {as_of.year - 3, as_of.year - 2, as_of.year - 1}
    if not required.issubset(complete_years):
        return Result(None, "BLOCKED", "three complete calendar years are required")
    if any(not event.source_verified or event.announcement_date > as_of for event in events):
        return Result(None, "BLOCKED", "unverified or not-yet-known dividend event")
    return dividend_continuity(events, complete_years, as_of)
