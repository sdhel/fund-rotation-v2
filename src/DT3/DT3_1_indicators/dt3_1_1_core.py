"""Pure indicator engine implementing FR-V2-INDICATORS-001 V3.2.

This module deliberately has no database, network, calendar-provider, or scoring
side effects. Callers must supply audited exchange-session rows and parameters.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import isfinite, sqrt
from statistics import mean
from typing import Iterable, Literal, Sequence

Status = Literal["VALID", "WARMUP", "INSUFFICIENT", "INVALID_INPUT", "BLOCKED"]
Smoothing = Literal["SMA", "EMA", "WILDER"]


@dataclass(frozen=True, slots=True)
class Result:
    value: float | None
    status: Status
    reason: str | None = None
    sample_count: int = 0


@dataclass(frozen=True, slots=True)
class OHLCBar:
    session: date
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None = None
    amount: float | None = None
    source_ok: bool = True
    is_exchange_session: bool = True


@dataclass(frozen=True, slots=True)
class DividendEvent:
    ex_date: date
    cash_per_unit: float
    announcement_date: date
    source_verified: bool
    share_basis: str


@dataclass(frozen=True, slots=True)
class ShareChangeEvent:
    effective_date: date
    k: float
    announcement_date: date
    source_verified: bool
    sequence: int | None = None


def _positive_int(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _finite(value: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(float(value)):
        raise ValueError(f"{name} must be finite")


def _prices(values: Sequence[float], name: str = "prices") -> list[float]:
    if any(isinstance(x, bool) for x in values):
        raise ValueError(f"{name} must not contain boolean values")
    out = [float(x) for x in values]
    for x in out:
        _finite(x, name)
        if x <= 0:
            raise ValueError(f"{name} must contain positive values")
    return out


def mean_n(values: Sequence[float], n: int) -> Result:
    _positive_int(n, "n")
    if len(values) < n:
        return Result(None, "INSUFFICIENT", "need n complete observations", len(values))
    if any(isinstance(x, bool) for x in values[-n:]):
        return Result(None, "INVALID_INPUT", "boolean sample values are not allowed", n)
    sample = [float(x) for x in values[-n:]]
    if not all(isfinite(x) for x in sample):
        return Result(None, "INVALID_INPUT", "non-finite sample", len(sample))
    return Result(sum(sample) / n, "VALID", sample_count=n)


def stdev(values: Sequence[float], n: int, ddof: int) -> Result:
    _positive_int(n, "n")
    if isinstance(ddof, bool) or not isinstance(ddof, int) or not 0 <= ddof < n:
        raise ValueError("ddof must be an integer satisfying 0 <= ddof < n")
    if len(values) < n:
        return Result(None, "INSUFFICIENT", "need n complete observations", len(values))
    if any(isinstance(x, bool) for x in values[-n:]):
        return Result(None, "INVALID_INPUT", "boolean sample values are not allowed", n)
    xs = [float(x) for x in values[-n:]]
    if not all(isfinite(x) for x in xs):
        return Result(None, "INVALID_INPUT", "non-finite sample", len(xs))
    avg = sum(xs) / n
    return Result(sqrt(sum((x - avg) ** 2 for x in xs) / (n - ddof)), "VALID", sample_count=n)


def return_n(prices: Sequence[float], n: int) -> Result:
    _positive_int(n, "n")
    xs = _prices(prices)
    if len(xs) < n + 1:
        return Result(None, "INSUFFICIENT", "requires n+1 valid prices", len(xs))
    return Result((xs[-1] / xs[-n-1] - 1.0) * 100.0, "VALID", sample_count=n + 1)


def ma_n(prices: Sequence[float], n: int) -> Result:
    return mean_n(_prices(prices), n)


def ema_series(prices: Sequence[float], n: int) -> list[float | None]:
    _positive_int(n, "n")
    xs = _prices(prices)
    out: list[float | None] = [None] * len(xs)
    if len(xs) < n:
        return out
    state = sum(xs[:n]) / n
    out[n - 1] = state
    alpha = 2.0 / (n + 1.0)
    for i in range(n, len(xs)):
        state = alpha * xs[i] + (1.0 - alpha) * state
        out[i] = state
    return out


def ema_n(prices: Sequence[float], n: int) -> Result:
    values = ema_series(prices, n)
    if not values or values[-1] is None:
        return Result(None, "INSUFFICIENT", "requires n valid prices", len(prices))
    return Result(float(values[-1]), "VALID", sample_count=len(prices))


def macd(
    prices: Sequence[float], fast_period: int, slow_period: int,
    signal_period: int, hist_multiplier: float, warmup_period: int,
) -> dict[str, list[Result]]:
    for name, value in (("fast_period", fast_period), ("slow_period", slow_period),
                        ("signal_period", signal_period), ("warmup_period", warmup_period)):
        _positive_int(value, name)
    if fast_period >= slow_period:
        raise ValueError("fast_period must be less than slow_period")
    _finite(hist_multiplier, "hist_multiplier")
    if hist_multiplier <= 0:
        raise ValueError("hist_multiplier must be > 0")
    minimum = slow_period + signal_period - 1
    if warmup_period < minimum:
        raise ValueError(f"warmup_period must be >= {minimum}")
    xs = _prices(prices)
    fast = ema_series(xs, fast_period)
    slow = ema_series(xs, slow_period)
    dif: list[float | None] = [
        (f - s) if f is not None and s is not None else None
        for f, s in zip(fast, slow)
    ]
    dea: list[float | None] = [None] * len(xs)
    valid_dif = [i for i, x in enumerate(dif) if x is not None]
    if len(valid_dif) >= signal_period:
        seed_indices = valid_dif[:signal_period]
        # The first signal_period DIF values must be consecutive in the valid price sequence.
        if seed_indices == list(range(seed_indices[0], seed_indices[0] + signal_period)):
            state = sum(float(dif[i]) for i in seed_indices) / signal_period
            dea[seed_indices[-1]] = state
            alpha = 2.0 / (signal_period + 1.0)
            for i in range(seed_indices[-1] + 1, len(xs)):
                if dif[i] is not None:
                    state = alpha * float(dif[i]) + (1.0 - alpha) * state
                    dea[i] = state
    hist: list[float | None] = [
        hist_multiplier * (float(d) - float(e)) if d is not None and e is not None else None
        for d, e in zip(dif, dea)
    ]
    output: dict[str, list[Result]] = {k: [] for k in ("ema_fast", "ema_slow", "dif", "dea", "hist", "delta_hist")}
    for i in range(len(xs)):
        warm = i + 1 < warmup_period
        for key, seq in (("ema_fast", fast), ("ema_slow", slow), ("dif", dif), ("dea", dea), ("hist", hist)):
            val = seq[i]
            status: Status = "WARMUP" if warm else ("VALID" if val is not None else "INSUFFICIENT")
            output[key].append(Result(float(val) if val is not None else None, status, None if val is not None else "indicator not initialized", min(i + 1, len(xs))))
        # Delta only compares the immediately previous exchange-session row.
        delta = hist[i] - hist[i - 1] if i > 0 and hist[i] is not None and hist[i - 1] is not None else None
        status = "WARMUP" if warm else ("VALID" if delta is not None else "INSUFFICIENT")
        output["delta_hist"].append(Result(delta, status, None if delta is not None else "no valid previous-session histogram", min(i + 1, len(xs))))
    return output


def _validate_bars(
    bars: Sequence[OHLCBar], instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> list[bool]:
    """Validate OHLC bars; reject booleans and malformed numbers at this boundary."""
    if instrument_type not in {"ETF", "INDEX"}:
        raise ValueError("instrument_type must be ETF or INDEX")

    def finite_number(value: object) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if isfinite(number) else None

    valid: list[bool] = []
    previous_date: date | None = None
    for bar in bars:
        if previous_date is not None and bar.session <= previous_date:
            raise ValueError("bars must be strictly ordered by session date")
        previous_date = bar.session
        o, h, l, c = (
            finite_number(bar.open), finite_number(bar.high),
            finite_number(bar.low), finite_number(bar.close),
        )
        ok = (
            bar.is_exchange_session and bar.source_ok
            and all(value is not None and value > 0 for value in (o, h, l, c))
        )
        if ok:
            assert o is not None and h is not None and l is not None and c is not None
            ok = h >= max(o, l, c) and l <= min(o, h, c)
        if ok and instrument_type == "ETF":
            volume = finite_number(bar.volume)
            amount = finite_number(bar.amount)
            ok = (
                volume is not None and amount is not None
                and volume > 0 and amount > 0
            )
        valid.append(bool(ok))
    return valid


def kdj(
    bars: Sequence[OHLCBar], rsv_period: int, k_smoothing: int,
    d_smoothing: int, initial_k: float, initial_d: float,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> dict[str, list[Result]]:
    for name, value in (("rsv_period", rsv_period), ("k_smoothing", k_smoothing), ("d_smoothing", d_smoothing)):
        _positive_int(value, name)
    for name, value in (("initial_k", initial_k), ("initial_d", initial_d)):
        _finite(value, name)
        if not 0 <= value <= 100:
            raise ValueError(f"{name} must be within [0, 100]")
    valid = _validate_bars(bars, instrument_type)
    keys = ("rsv", "k", "d", "j")
    out = {k: [] for k in keys}
    state_k, state_d = initial_k, initial_d
    for i, bar in enumerate(bars):
        start = i - rsv_period + 1
        window_ok = start >= 0 and all(valid[start:i + 1])
        rsv: float | None = None
        if window_ok:
            hs = [float(bars[j].high) for j in range(start, i + 1)]  # type: ignore[arg-type]
            ls = [float(bars[j].low) for j in range(start, i + 1)]  # type: ignore[arg-type]
            denominator = max(hs) - min(ls)
            if denominator != 0:
                rsv = (float(bar.close) - min(ls)) / denominator * 100.0  # type: ignore[arg-type]
        if rsv is None:
            state_k, state_d = initial_k, initial_d
            vals = (None, None, None, None)
        else:
            state_k = ((k_smoothing - 1) * state_k + rsv) / k_smoothing
            state_d = ((d_smoothing - 1) * state_d + state_k) / d_smoothing
            vals = (rsv, state_k, state_d, 3 * state_k - 2 * state_d)
        for key, value in zip(keys, vals):
            out[key].append(Result(value, "VALID" if value is not None else "INSUFFICIENT", None if value is not None else "RSV window invalid or incomplete", rsv_period if value is not None else 0))
    return out


def _smooth(values: list[float | None], n: int, method: Smoothing) -> list[float | None]:
    _positive_int(n, "period")
    if method not in ("SMA", "EMA", "WILDER"):
        raise ValueError("smoothing_method must be SMA, EMA, or WILDER")
    out: list[float | None] = [None] * len(values)
    run: list[float] = []
    state: float | None = None
    for i, value in enumerate(values):
        if value is None:
            run, state = [], None
            continue
        run.append(value)
        if method == "SMA":
            if len(run) >= n:
                out[i] = sum(run[-n:]) / n
        elif state is None:
            if len(run) >= n:
                state = sum(run[:n]) / n
                out[i] = state
        else:
            alpha = (2.0 / (n + 1.0)) if method == "EMA" else (1.0 / n)
            state = alpha * value + (1.0 - alpha) * state
            out[i] = state
    return out


def rsi(
    closes: Sequence[float | None], rsi_period: int,
    smoothing_method: Smoothing, initialization_method: str,
    consecutive_valid: Sequence[bool] | None = None,
) -> list[Result]:
    _positive_int(rsi_period, "rsi_period")
    expected = {"SMA": "ROLLING_WINDOW", "EMA": "FIRST_N_CHANGE_SMA", "WILDER": "FIRST_N_CHANGE_SMA"}
    if smoothing_method not in expected or initialization_method != expected[smoothing_method]:
        raise ValueError("initialization_method does not match smoothing_method")
    if consecutive_valid is not None:
        if len(consecutive_valid) != len(closes):
            raise ValueError("consecutive_valid length must match closes")
        if any(not isinstance(value, bool) for value in consecutive_valid):
            raise ValueError("consecutive_valid values must be booleans")

    def valid_close(value: object) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if isfinite(number) and number > 0 else None

    normalized = [valid_close(value) for value in closes]
    changes: list[float | None] = [None] * len(closes)
    for i in range(1, len(closes)):
        ok = normalized[i] is not None and normalized[i - 1] is not None
        if consecutive_valid is not None:
            ok = ok and consecutive_valid[i] and consecutive_valid[i - 1]
        if ok:
            assert normalized[i] is not None and normalized[i - 1] is not None
            changes[i] = normalized[i] - normalized[i - 1]
    gains = [None if x is None else max(x, 0.0) for x in changes]
    losses = [None if x is None else max(-x, 0.0) for x in changes]
    avg_gain = _smooth(gains, rsi_period, smoothing_method)
    avg_loss = _smooth(losses, rsi_period, smoothing_method)
    out: list[Result] = []
    for g, loss in zip(avg_gain, avg_loss):
        if g is None or loss is None:
            out.append(Result(None, "INSUFFICIENT", "requires n consecutive valid changes"))
        elif g > 0 and loss == 0:
            out.append(Result(100.0, "VALID", sample_count=rsi_period))
        elif g == 0 and loss > 0:
            out.append(Result(0.0, "VALID", sample_count=rsi_period))
        elif g == 0 and loss == 0:
            out.append(Result(50.0, "VALID", sample_count=rsi_period))
        else:
            rs = g / loss
            out.append(Result(100.0 - 100.0 / (1.0 + rs), "VALID", sample_count=rsi_period))
    return out


def bias(prices: Sequence[float], period: int, ma_method: Literal["SMA", "EMA"]) -> Result:
    xs = _prices(prices)
    avg = ma_n(xs, period) if ma_method == "SMA" else ema_n(xs, period) if ma_method == "EMA" else None
    if avg is None:
        raise ValueError("ma_method must be SMA or EMA")
    if avg.value is None or avg.value <= 0:
        return Result(None, "INSUFFICIENT", "moving average unavailable or non-positive")
    return Result((xs[-1] - avg.value) / avg.value * 100.0, "VALID", sample_count=period)


def bollinger(
    prices: Sequence[float], period: int, ma_method: Literal["SMA", "EMA"],
    band_multiplier: float, std_ddof: int,
) -> dict[str, Result]:
    xs = _prices(prices)
    _positive_int(period, "period")
    _finite(band_multiplier, "band_multiplier")
    if band_multiplier <= 0:
        raise ValueError("band_multiplier must be > 0")
    mid = ma_n(xs, period) if ma_method == "SMA" else ema_n(xs, period) if ma_method == "EMA" else None
    if mid is None:
        raise ValueError("ma_method must be SMA or EMA")
    sd = stdev(xs, period, std_ddof)
    if mid.value is None or sd.value is None:
        missing = Result(None, "INSUFFICIENT", "complete consecutive price window required", min(len(xs), period))
        return {"mid": mid, "std": sd, "upper": missing, "lower": missing}
    return {"mid": mid, "std": sd,
            "upper": Result(mid.value + band_multiplier * sd.value, "VALID", sample_count=period),
            "lower": Result(mid.value - band_multiplier * sd.value, "VALID", sample_count=period)}


def atr(
    bars: Sequence[OHLCBar], atr_period: int, smoothing_method: Smoothing,
    initialization_method: str, first_tr_policy: Literal["HIGH_LOW_RANGE", "INVALID"],
    warmup_period: int,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> list[Result]:
    _positive_int(atr_period, "atr_period")
    _positive_int(warmup_period, "warmup_period")
    if warmup_period < atr_period:
        raise ValueError("warmup_period must be >= atr_period")
    expected = "ROLLING_WINDOW" if smoothing_method == "SMA" else "FIRST_N_TR_SMA"
    if smoothing_method not in ("SMA", "EMA", "WILDER") or initialization_method != expected:
        raise ValueError("initialization_method does not match smoothing_method")
    if first_tr_policy not in ("HIGH_LOW_RANGE", "INVALID"):
        raise ValueError("invalid first_tr_policy")
    valid = _validate_bars(bars, instrument_type)
    tr: list[float | None] = [None] * len(bars)
    for i, bar in enumerate(bars):
        if not valid[i]:
            continue
        if i == 0:
            if first_tr_policy == "HIGH_LOW_RANGE":
                tr[i] = float(bar.high) - float(bar.low)  # type: ignore[arg-type]
            continue
        # The immediately preceding exchange-session row must itself be valid.
        if valid[i - 1]:
            h, l, pc = float(bar.high), float(bar.low), float(bars[i - 1].close)  # type: ignore[arg-type]
            tr[i] = max(h - l, abs(h - pc), abs(l - pc))
    smoothed = _smooth(tr, atr_period, smoothing_method)
    out: list[Result] = []
    run = 0
    for i, value in enumerate(smoothed):
        if tr[i] is None:
            run = 0
        else:
            run += 1
        if value is None:
            out.append(Result(None, "INSUFFICIENT", "ATR warmup or interrupted TR sequence", run))
        elif run < warmup_period:
            out.append(Result(value, "WARMUP", "warmup_period not reached", run))
        else:
            out.append(Result(value, "VALID", sample_count=run))
    return out


def volatility(
    bars: Sequence[OHLCBar], n: int, annualization_factor: float, ddof: int,
    instrument_type: Literal["ETF", "INDEX"] = "ETF",
) -> Result:
    _positive_int(n, "n")
    _finite(annualization_factor, "annualization_factor")
    if annualization_factor <= 0:
        raise ValueError("annualization_factor must be > 0")
    valid = _validate_bars(bars, instrument_type)
    samples: list[float] = []
    for i in range(1, len(bars)):
        if valid[i] and valid[i - 1]:
            samples.append(float(bars[i].close) / float(bars[i - 1].close) - 1.0)  # type: ignore[arg-type]
    sd = stdev(samples, n, ddof)
    if sd.value is None:
        return sd
    return Result(sd.value * sqrt(annualization_factor) * 100.0, "VALID", sample_count=n)


def max_drawdown(prices: Sequence[float], n: int) -> Result:
    _positive_int(n, "n")
    xs = _prices(prices)
    if len(xs) < n:
        return Result(None, "INSUFFICIENT", "requires n complete valid prices", len(xs))
    window = xs[-n:]
    peak = window[0]
    max_dd = 0.0
    for price in window:
        peak = max(peak, price)
        dd = price / peak - 1.0
        if dd <= 0:
            max_dd = max(max_dd, abs(dd))
    return Result(max_dd * 100.0, "VALID", sample_count=n)


def average_amount(amounts: Sequence[float], n: int) -> Result:
    _positive_int(n, "n")
    if len(amounts) < n:
        return Result(None, "INSUFFICIENT", "requires n effective trading-day amounts", len(amounts))
    xs = [float(x) for x in amounts[-n:]]
    if not all(isfinite(x) and x > 0 for x in xs):
        return Result(None, "INVALID_INPUT", "all effective-day amounts must be positive and finite", len(xs))
    return Result(sum(xs) / n, "VALID", sample_count=n)


def dividend_adjusted_prices(
    bars: Sequence[OHLCBar], dividends: Sequence[DividendEvent],
    share_changes: Sequence[ShareChangeEvent], as_of: date,
) -> list[OHLCBar]:
    """Apply separately auditable cash-dividend and share-unit factors to historical OHLC."""
    if any(bars[i].session >= bars[i + 1].session for i in range(len(bars) - 1)):
        raise ValueError("bars must be strictly ordered")
    eligible_shares = [e for e in share_changes if e.announcement_date <= as_of and e.effective_date <= as_of]
    for e in eligible_shares:
        _finite(e.k, "share-change k")
        if e.k <= 0 or not e.source_verified:
            raise ValueError("unverified or invalid share-change event blocks adjustment")
    by_date: dict[date, list[ShareChangeEvent]] = {}
    for e in eligible_shares:
        by_date.setdefault(e.effective_date, []).append(e)
    for day_events in by_date.values():
        if len(day_events) > 1 and (any(e.sequence is None for e in day_events) or len({e.sequence for e in day_events}) != len(day_events)):
            raise ValueError("same-day share-change ordering is unverified")

    eligible_divs = [e for e in dividends if e.announcement_date <= as_of and e.ex_date <= as_of]
    # A same-day cash distribution and share-unit change can depend on the
    # legal order and the per-unit share basis. Do not assume the factors
    # commute merely because both can be represented as multipliers.
    share_dates = {event.effective_date for event in eligible_shares}
    dividend_dates = {event.ex_date for event in eligible_divs}
    if share_dates & dividend_dates:
        raise ValueError("same-day cash dividend/share change ordering and share basis are unverified")
    for e in eligible_divs:
        _finite(e.cash_per_unit, "cash_per_unit")
        if e.cash_per_unit <= 0 or not e.source_verified:
            raise ValueError("unverified or invalid dividend event blocks adjustment")
    by_ex: dict[date, list[DividendEvent]] = {}
    for e in eligible_divs:
        by_ex.setdefault(e.ex_date, []).append(e)

    factors: list[tuple[date, float]] = []
    for ex_day, events in by_ex.items():
        bases = {e.share_basis for e in events}
        if len(bases) != 1:
            raise ValueError("same ex-date dividends must first be unified to one share basis")
        idx = next((i for i, b in enumerate(bars) if b.session == ex_day), None)
        if idx is None or idx == 0:
            raise ValueError("missing ex-date row or immediately preceding exchange-session close")
        prev = bars[idx - 1]
        if prev.close is None or not isfinite(prev.close) or prev.close <= 0 or not prev.source_ok:
            raise ValueError("immediately preceding session close is invalid; adjustment blocked")
        # No fallback to an earlier valid bar.
        d_total = sum(e.cash_per_unit for e in events)
        if prev.close <= d_total:
            raise ValueError("previous close must exceed verified per-unit distribution")
        factors.append((ex_day, (prev.close - d_total) / prev.close))

    adjusted: list[OHLCBar] = []
    for bar in bars:
        share_factor = 1.0
        for event in eligible_shares:
            if bar.session < event.effective_date:
                share_factor *= 1.0 / event.k
        cash_factor = 1.0
        for ex_day, factor in factors:
            if bar.session < ex_day:
                cash_factor *= factor
        factor = share_factor * cash_factor
        adjusted.append(OHLCBar(
            session=bar.session,
            open=bar.open * factor if bar.open is not None else None,
            high=bar.high * factor if bar.high is not None else None,
            low=bar.low * factor if bar.low is not None else None,
            close=bar.close * factor if bar.close is not None else None,
            volume=bar.volume, amount=bar.amount, source_ok=bar.source_ok,
            is_exchange_session=bar.is_exchange_session,
        ))
    return adjusted


def dividend_yield_12m(
    events: Sequence[DividendEvent], current_price: float, as_of: date,
    data_complete: bool,
) -> Result:
    _finite(current_price, "current_price")
    if current_price <= 0:
        raise ValueError("current_price must be > 0")
    if not data_complete:
        return Result(None, "BLOCKED", "12-month distribution history is not verified complete")
    # Calendar-month subtraction with month-end clamping.
    month_index = as_of.year * 12 + as_of.month - 1 - 12
    y, m0 = divmod(month_index, 12)
    m = m0 + 1
    import calendar
    start = date(y, m, min(as_of.day, calendar.monthrange(y, m)[1]))
    total = 0.0
    for e in events:
        if e.ex_date > as_of:
            continue
        if start < e.ex_date <= as_of:
            if not e.source_verified or e.announcement_date > as_of:
                return Result(None, "BLOCKED", "unverified or not-yet-known dividend event in window")
            _finite(e.cash_per_unit, "cash_per_unit")
            if e.cash_per_unit <= 0:
                return Result(None, "BLOCKED", "invalid dividend amount")
            total += e.cash_per_unit
    return Result(total / current_price * 100.0, "VALID", sample_count=sum(1 for e in events if start < e.ex_date <= as_of))


def dividend_continuity(
    events: Sequence[DividendEvent], complete_years: set[int], as_of: date,
) -> Result:
    if len(complete_years) < 3:
        return Result(None, "BLOCKED", "three complete and verified calendar years required")
    years = [y for y in range(as_of.year - 1, as_of.year - 4, -1)]
    if not set(years).issubset(complete_years):
        return Result(None, "BLOCKED", "one or more annual distribution records are incomplete")
    for e in events:
        if not e.source_verified:
            return Result(None, "BLOCKED", "unverified distribution event")
    count = 0
    for year in years:
        if any(e.ex_date.year == year and e.ex_date < date(as_of.year, 1, 1) for e in events):
            count += 1
        else:
            break
    return Result(float(count), "VALID", sample_count=3)


def dividend_cv(
    annual_amounts: Sequence[float], data_complete: bool,
) -> Result:
    if len(annual_amounts) != 3 or not data_complete:
        return Result(None, "BLOCKED", "requires three complete verified annual totals")
    xs = [float(x) for x in annual_amounts]
    if not all(isfinite(x) and x >= 0 for x in xs):
        return Result(None, "INVALID_INPUT", "annual amounts must be finite and non-negative")
    avg = sum(xs) / 3.0
    if avg <= 0:
        return Result(None, "BLOCKED", "average annual dividend must be > 0")
    sd = stdev(xs, 3, 0)
    assert sd.value is not None
    return Result(sd.value / avg * 100.0, "VALID", sample_count=3)
