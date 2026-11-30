"""基金轮动 V2.0 统一执行入口。

将各子模块按数据依赖顺序串联。修改下方 RUN_* 开关：
1 = 执行，0 = 跳过。
"""

import sys
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import Final

# ============================================================
# 执行开关：1 = 执行，0 = 跳过
# ============================================================

# 第一阶段：数据库和ETF基础资料
RUN_INIT_DATABASE: Final[int] = 1
RUN_SEED_ETFS: Final[int] = 1

# 第二阶段：历史数据
RUN_HISTORICAL_QUOTES: Final[int] = 0
RUN_HISTORICAL_NAV: Final[int] = 0

# 第三阶段：当天数据
RUN_TODAY_QUOTES: Final[int] = 0
RUN_LATEST_NAV: Final[int] = 0

# 第四阶段及以后：后续开发模块（当前尚未实现，保持为0）
RUN_TECHNICAL_INDICATORS: Final[int] = 1
RUN_DIVIDENDS: Final[int] = 0
RUN_SCORING: Final[int] = 0
RUN_REPORT: Final[int] = 0

# 历史数据起始日期，可按需要修改，格式必须为 YYYYMMDD
QUOTE_HISTORY_START_DATE: Final[str] = "20260101"
NAV_HISTORY_START_DATE: Final[str] = "20000101"


def _invoke_cli(
    module_name: str,
    entry_point: Callable[[], None],
    arguments: Sequence[str],
) -> None:
    """在当前进程中调用已有模块的CLI入口，并安全恢复命令行参数。"""
    original_argv: list[str] = sys.argv
    sys.argv = [module_name, *arguments]
    try:
        entry_point()
    finally:
        sys.argv = original_argv


def _run_stage(
    stage_name: str,
    switch: int,
    action: Callable[[], None],
) -> None:
    """根据0/1开关执行或跳过一个过程；执行失败时停止后续流程。"""
    if type(switch) is not int or switch not in (0, 1):
        raise ValueError(f"{stage_name} 开关只能设置为整数 0 或 1")

    if switch == 0:
        print(f"[跳过] {stage_name}")
        return

    print(f"\n[开始] {stage_name}")
    action()
    print(f"[完成] {stage_name}")


def _init_database() -> None:
    from .init_db import initialize_db

    initialize_db()
    print("[成功] 数据库表结构初始化完成。")


def _seed_etfs() -> None:
    from .seed_etfs import main as seed_main

    seed_main()


def _import_historical_quotes() -> None:
    from .fetch_quotes import main as quotes_main

    end_date: str = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    _invoke_cli(
        "fetch_quotes",
        quotes_main,
        [
            "--start",
            QUOTE_HISTORY_START_DATE,
            "--end",
            end_date,
        ],
    )


def _import_historical_nav() -> None:
    from .fetch_nav_history import main as nav_history_main

    end_date: str = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    _invoke_cli(
        "fetch_nav_history",
        nav_history_main,
        [
            "--start-date",
            NAV_HISTORY_START_DATE,
            "--end-date",
            end_date,
        ],
    )


def _import_today_quotes() -> None:
    from .fetch_quotes import main as quotes_main

    today: str = date.today().strftime("%Y%m%d")
    _invoke_cli(
        "fetch_quotes",
        quotes_main,
        ["--start", today, "--end", today],
    )


def _fetch_latest_nav() -> None:
    from .fetch_nav import main as nav_main

    # 当前 fetch_nav.py 只查询并显示最新净值，尚未写入 daily_nav。
    _invoke_cli("fetch_nav", nav_main, [])


def _calculate_technical_indicators() -> None:
    from .calculate_indicators import main as indicators_main

    indicators_main()


def _not_implemented(stage_name: str) -> None:
    """防止尚未开发的流程被误认为已执行。"""
    raise NotImplementedError(
        f"{stage_name} 模块尚未开发。请保持对应 RUN_* 开关为0。"
    )


def main() -> None:
    """按开关和依赖顺序执行基金轮动各子过程。"""
    print("=" * 60)
    print("基金轮动 V2.0 - 统一执行入口")
    print("执行规则：1 = 执行，0 = 跳过；任一过程报错则停止后续流程。")
    print("=" * 60)

    _run_stage("1.1 初始化数据库", RUN_INIT_DATABASE, _init_database)
    _run_stage("1.2 导入ETF基础资料", RUN_SEED_ETFS, _seed_etfs)

    _run_stage("2.1 导入历史行情", RUN_HISTORICAL_QUOTES, _import_historical_quotes)
    _run_stage("2.2 导入历史净值", RUN_HISTORICAL_NAV, _import_historical_nav)

    _run_stage("3.1 导入当天行情", RUN_TODAY_QUOTES, _import_today_quotes)
    _run_stage("3.2 获取最新净值快照（当前只显示，不入库）", RUN_LATEST_NAV, _fetch_latest_nav)

    _run_stage(
        "4. 计算技术指标",
        RUN_TECHNICAL_INDICATORS,
        _calculate_technical_indicators,
    )
    _run_stage(
        "5. 导入/更新分红数据",
        RUN_DIVIDENDS,
        lambda: _not_implemented("分红数据采集"),
    )
    _run_stage(
        "6. 计算综合评分",
        RUN_SCORING,
        lambda: _not_implemented("综合评分"),
    )
    _run_stage(
        "7. 生成投资分析报告",
        RUN_REPORT,
        lambda: _not_implemented("投资分析报告"),
    )

    print("\n" + "=" * 60)
    print("[完成] 本次启用的流程均已执行结束。")
    print("=" * 60)


if __name__ == "__main__":
    main()
