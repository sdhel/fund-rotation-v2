"""采集模块共用的请求控制、限流识别与日期校验。"""

import math
from datetime import date, datetime

DEFAULT_SLEEP_SECONDS: float = 2.0


def validate_date(value: str) -> str:
    """严格校验 YYYYMMDD 日期，并返回标准化字符串。"""
    if len(value) != 8 or not value.isascii() or not value.isdigit():
        raise ValueError(f"日期格式错误：{value}，应为YYYYMMDD")
    try:
        parsed: date = datetime.strptime(value, "%Y%m%d").date()
    except ValueError as exc:
        raise ValueError(f"日期无效：{value}，应为真实日历日期YYYYMMDD") from exc
    return parsed.strftime("%Y%m%d")


def validate_date_range(start_date: str, end_date: str) -> tuple[str, str]:
    """校验开始/结束日期及先后顺序。"""
    start: str = validate_date(start_date)
    end: str = validate_date(end_date)
    if start > end:
        raise ValueError("结束日期不能早于开始日期")
    return start, end


def validate_sleep(value: float) -> float:
    """校验请求间隔必须是有限且非负的秒数。"""
    if not math.isfinite(value) or value < 0:
        raise ValueError("--sleep必须是大于或等于0的有限数字")
    return value


def is_rate_limit_error(exc: Exception) -> bool:
    """识别常见限流异常、HTTP 429及限流提示文本。"""
    name: str = type(exc).__name__.lower()
    message: str = str(exc).lower()
    markers: tuple[str, ...] = (
        "ratelimit",
        "rate limit",
        "too many requests",
        "请求过于频繁",
        "访问频率",
        "限流",
        "429",
    )
    return any(marker in name or marker in message for marker in markers)
