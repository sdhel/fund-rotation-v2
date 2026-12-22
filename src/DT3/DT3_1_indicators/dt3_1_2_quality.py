"""Input quality checks required before formal V3.2 indicator calculation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Literal, Sequence

from .dt3_1_1_core import OHLCBar


@dataclass(frozen=True, slots=True)
class BarQuality:
    session: date
    valid: bool
    reason: str | None


def validate_ohlcv_sessions(
    bars: Sequence[OHLCBar], instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> list[BarQuality]:
    """Validate ordered exchange sessions; ETF effective days must have positive volume/amount."""
    if instrument_type not in {"ETF", "INDEX"}:
        raise ValueError("instrument_type must be ETF or INDEX")
    results: list[BarQuality] = []
    previous: date | None = None
    for bar in bars:
        reason: str | None = None
        if previous is not None and bar.session <= previous:
            raise ValueError("session dates must be strictly increasing")
        previous = bar.session
        if not bar.is_exchange_session:
            reason = "NOT_EXCHANGE_SESSION"
        elif not bar.source_ok:
            reason = "SOURCE_UNVERIFIED"
        else:
            fields = {"open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close}
            if instrument_type == "ETF":
                fields.update({"volume": bar.volume, "amount": bar.amount})
            for name, value in fields.items():
                if value is None:
                    reason = f"MISSING_{name.upper()}"
                    break
                if isinstance(value, bool):
                    reason = f"NON_NUMERIC_{name.upper()}"
                    break
                try:
                    number = float(value)
                except (TypeError, ValueError, OverflowError):
                    reason = f"NON_NUMERIC_{name.upper()}"
                    break
                if not isfinite(number):
                    reason = f"NON_FINITE_{name.upper()}"
                    break
                if name in {"open", "high", "low", "close"} and number <= 0:
                    reason = f"NON_POSITIVE_{name.upper()}"
                    break
                if name in {"volume", "amount"} and number < 0:
                    reason = f"NEGATIVE_{name.upper()}"
                    break
                if name in {"volume", "amount"} and number == 0:
                    reason = f"ZERO_TRADE_{name.upper()}"
                    break
            if reason is None:
                o, h, l, c = (float(x) for x in (bar.open, bar.high, bar.low, bar.close))  # type: ignore[arg-type]
                if h < max(o, l, c):
                    reason = "INVALID_OHLC_HIGH"
                elif l > min(o, h, c):
                    reason = "INVALID_OHLC_LOW"
        results.append(BarQuality(bar.session, reason is None, reason))
    return results
