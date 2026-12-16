"""基金轮动 V2.0 统一执行入口。

流程开关和历史数据起始日期统一从 config/pipeline.json 读取。
开关规则：整数1=执行，整数0=跳过。
"""

import json
import sys
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from typing import TypedDict, cast

from .DT1.acquisition import validate_date_range
from .DT0.dt0_1_db import ROOT


class ExecutionConfig(TypedDict):
    run_init_database: int
    run_seed_etfs: int
    run_historical_quotes: int
    run_historical_nav: int
    run_today_quotes: int
    run_today_historical_quotes: int
    run_latest_nav: int
    run_latest_official_nav: int
    run_validate_nav: int
    run_technical_indicators: int
    run_dividends: int
    run_scoring: int
    run_report: int


class HistoryConfig(TypedDict):
    quote_history_start_date: str
    nav_history_start_date: str


class PipelineConfig(TypedDict):
    execution: ExecutionConfig
    history: HistoryConfig


CONFIG_PATH = ROOT / "config" / "pipeline.json"


def load_pipeline_config() -> PipelineConfig:
    """读取并严格校验主流程配置。"""
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(f"主流程配置文件不存在：{CONFIG_PATH}")

    with CONFIG_PATH.open("r", encoding="utf-8") as config_file:
        raw_config: object = json.load(config_file)

    if not isinstance(raw_config, dict):
        raise ValueError("pipeline.json顶层必须是JSON对象")

    try:
        execution: object = raw_config["execution"]
        history: object = raw_config["history"]
    except KeyError as exc:
        raise ValueError(f"pipeline.json缺少配置分组：{exc}") from exc

    if not isinstance(execution, dict) or not isinstance(history, dict):
        raise ValueError("execution和history必须是JSON对象")

    execution_config = cast(ExecutionConfig, execution)
    history_config = cast(HistoryConfig, history)

    required_switches: tuple[str, ...] = (
        "run_init_database",
        "run_seed_etfs",
        "run_historical_quotes",
        "run_historical_nav",
        "run_today_quotes",
        "run_today_historical_quotes",
        "run_latest_nav",
        "run_latest_official_nav",
        "run_validate_nav",
        "run_technical_indicators",
        "run_dividends",
        "run_scoring",
        "run_report",
    )
    for key in required_switches:
        if key not in execution_config:
            raise ValueError(f"pipeline.json缺少执行开关：{key}")
        value: object = execution_config[key]
        if type(value) is not int or value not in (0, 1):
            raise ValueError(f"{key}只能设置为整数0或1，当前值：{value!r}")

    try:
        quote_start: str = history_config["quote_history_start_date"]
        nav_start: str = history_config["nav_history_start_date"]
    except KeyError as exc:
        raise ValueError(f"pipeline.json缺少历史日期配置：{exc}") from exc

    # 同时校验日期格式及日期本身的有效性。
    validate_date_range(quote_start, quote_start)
    validate_date_range(nav_start, nav_start)

    return {
        "execution": execution_config,
        "history": history_config,
    }


def _invoke_cli(
    module_name: str,
    entry_point: Callable[[], int | None],
    arguments: Sequence[str],
) -> int | None:
    """在当前进程中调用已有模块的CLI入口，并安全恢复命令行参数。"""
    original_argv: list[str] = sys.argv
    sys.argv = [module_name, *arguments]
    try:
        return entry_point()
    finally:
        sys.argv = original_argv


def _run_stage(
    stage_name: str,
    switch: int,
    action: Callable[[], int | None],
) -> None:
    """根据0/1开关执行或跳过一个过程；执行失败时停止后续流程。"""
    if type(switch) is not int or switch not in (0, 1):
        raise ValueError(f"{stage_name}开关只能设置为整数0或1")

    if switch == 0:
        print(f"[跳过] {stage_name}")
        return

    print(f"\n[开始] {stage_name}")
    result: int | None = action()
    if type(result) is int and result != 0:
        raise RuntimeError(f"{stage_name}执行失败，子模块退出码：{result}")
    print(f"[完成] {stage_name}")


def _init_database() -> None:
    from .DT0.dt0_2_init_db import initialize_db

    initialize_db()
    print("[成功] 数据库表结构初始化完成。")


def _seed_etfs() -> None:
    from .DT1.seed_etfs import main as seed_main

    seed_main()


def _import_historical_quotes(start_date: str) -> None:
    from .DT1.DT1_1_fetch_quotes import main as quotes_main

    end_date: str = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    _invoke_cli(
        "fetch_quotes",
        quotes_main,
        ["--start", start_date, "--end", end_date],
    )


def _import_historical_nav(start_date: str) -> int | None:
    from .DT1.fetch_nav_history import main as nav_history_main

    end_date: str = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
    return _invoke_cli(
        "fetch_nav_history",
        nav_history_main,
        ["--start-date", start_date, "--end-date", end_date],
    )


def _import_today_quotes() -> None:
    """采集盘中腾讯实时行情快照。"""
    from .DT1.fetch_realtime_quotes import main as realtime_main

    _invoke_cli("fetch_realtime_quotes", realtime_main, [])


def _import_today_historical_quotes() -> None:
    """收盘后通过历史日线接口补齐当日正式行情。"""
    from .DT1.DT1_1_fetch_quotes import main as quotes_main

    today: str = date.today().strftime("%Y%m%d")
    _invoke_cli("fetch_quotes", quotes_main, ["--start", today, "--end", today])


def _fetch_latest_nav() -> None:
    from .DT1.fetch_nav import main as nav_main

    # 当前fetch_nav.py只查询并显示最新净值，尚未写入daily_nav。
    _invoke_cli("fetch_nav", nav_main, [])


def _fetch_latest_official_nav() -> int:
    from .DT1.fetch_nav_history import fetch_latest_nav

    return fetch_latest_nav()


def _validate_nav_quality() -> int:
    from .DT2.validate_nav import run_quality_check

    return run_quality_check()


def _calculate_technical_indicators() -> None:
    """Fail closed until the verified V3.2 adjustment and persistence pipeline is wired."""
    raise NotImplementedError(
        "V3.2 formal indicator pipeline is not yet production-ready: verified "
        "cash-dividend/share-change adjustment and audited persistence must be "
        "completed first. The legacy calculate_indicators.py path is disabled "
        "to prevent unadjusted quotes from being written as formal indicators."
    )


def _fetch_dividends() -> int:
    """采集当前年度ETF分红；历史补录通过独立CLI指定年份区间。"""
    from .DT1.fetch_dividends import main as dividends_main

    result: int | None = _invoke_cli("fetch_dividends", dividends_main, [])
    if type(result) is int and result != 0:
        return result

    from .DT2.validate_dividends import run_quality_check

    return run_quality_check()


def _not_implemented(stage_name: str) -> None:
    """防止尚未开发的流程被误认为已执行。"""
    raise NotImplementedError(
        f"{stage_name}模块尚未开发。请保持对应执行开关为0。"
    )


def main() -> None:
    """按config/pipeline.json中的开关和依赖顺序执行各子过程。"""
    config: PipelineConfig = load_pipeline_config()
    switches: ExecutionConfig = config["execution"]
    history: HistoryConfig = config["history"]

    print("=" * 60)
    print("基金轮动 V2.0 - 统一执行入口")
    print(f"配置文件：{CONFIG_PATH}")
    print("执行规则：1=执行，0=跳过；任一过程报错则停止后续流程。")
    print("=" * 60)

    _run_stage("1.1 初始化数据库", switches["run_init_database"], _init_database)
    _run_stage("1.2 导入ETF基础资料", switches["run_seed_etfs"], _seed_etfs)

    _run_stage(
        "2.1 导入历史行情",
        switches["run_historical_quotes"],
        lambda: _import_historical_quotes(history["quote_history_start_date"]),
    )
    _run_stage(
        "2.2 导入历史净值",
        switches["run_historical_nav"],
        lambda: _import_historical_nav(history["nav_history_start_date"]),
    )

    _run_stage("3.1 盘中实时行情快照", switches["run_today_quotes"], _import_today_quotes)
    _run_stage(
        "3.2 收盘后补齐当日正式日线",
        switches["run_today_historical_quotes"],
        _import_today_historical_quotes,
    )
    _run_stage(
        "3.3 获取最新净值快照（当前只显示，不入库）",
        switches["run_latest_nav"],
        _fetch_latest_nav,
    )

    _run_stage(
        "3.4 获取最新正式净值并写入daily_nav",
        switches["run_latest_official_nav"],
        _fetch_latest_official_nav,
    )
    _run_stage(
        "3.5 历史净值数据质量检查",
        switches["run_validate_nav"],
        _validate_nav_quality,
    )

    _run_stage(
        "4. 计算技术指标",
        switches["run_technical_indicators"],
        _calculate_technical_indicators,
    )
    _run_stage(
        "5. 导入/更新分红数据",
        switches["run_dividends"],
        _fetch_dividends,
    )
    _run_stage(
        "6. 计算综合评分",
        switches["run_scoring"],
        lambda: _not_implemented("综合评分"),
    )
    _run_stage(
        "7. 生成投资分析报告",
        switches["run_report"],
        lambda: _not_implemented("投资分析报告"),
    )

    print("\n" + "=" * 60)
    print("[完成] 本次启用的流程均已执行结束。")
    print("=" * 60)


if __name__ == "__main__":
    main()
