# DT2 程序设计说明

扫描基准：`38d915a`。DT2提供官方交易日历的独立归档/人工核对能力，以及净值、分红只读质量检查。**现行行情和指标链路不再强制依赖DT2日历**：有效行情记录并通过来源审计才是有效样本；没有行情不补bar；有行情但质量或来源异常则阻断。

## `src/DT2/__init__.py`
- 职责：DT2包标识，无业务入口和副作用。数量不适用。

## `src/DT2/DT2_2_trading_calendar/__init__.py`
- 职责：导出交易日历模块公开API。无独立数据处理流程。
- 数量：不处理业务记录。修改导出符号时检查所有导入调用方。

## `src/DT2/DT2_2_trading_calendar/calendar.py`
- 职责：官方交易日历Schema、来源文档、版本导入/复核/撤销、日期查询及历史审计联动。
- 接口：`CalendarValidation`、`initialize_trading_calendar_schema`、`import_official_calendar`、`verify_calendar_version`、`revoke_calendar_version`、`validate_quote_calendar`、`validate_and_update_quote_audit`等。
- 输入：SQLite连接、市场代码、版本、日期覆盖、逐日标记、官方URL、文件名、SHA和人工复核信息。
- 输出/副作用：日历版本/日期/来源文件/历史审计表写入或状态变更。
- 数量对账：导入自然日数必须等于覆盖区间逐日标记数；来源文档登记数与各自哈希逐一核对；替代/撤销前后受影响行情审计行数必须可追溯。
- 风险：官方域名检查不等于公告内容已人工核实；版本操作必须保留历史。当前日历不作为行情和指标的强制前置闸门，不得擅自恢复旧强制依赖。
- 修改前检查：细分2.1/2.2、细分1.0/3.0当前交易日规则、`test_trading_calendar.py`、`test_index_calendar.py`。

## `src/DT2/DT2_2_trading_calendar/cli.py`
- 职责：日历文件SHA计算、逐日CSV和来源清单装载、命令分派。
- 接口：`_sha256`、`_load_days`、`_load_source_manifest`、`main`。
- 输入：命令行参数、日历CSV、来源清单和官方文件路径。
- 输出/副作用：调用calendar模块；根据子命令可能写入数据库。
- 数量对账：CSV物理行数、有效日期数、重复/格式错误行数、来源文档数及成功登记数分开统计；文件行数不等于有效日期数。
- 风险：执行导入/复核/撤销前必须核对命令参数和数据库路径；不能在只读检查中调用写入子命令。
- 修改前检查：calendar.py、细分2.2和CLI测试。

## `src/DT2/validate_nav.py`
- 职责：只读检查daily_nav的代码覆盖、日期、数值和质量问题。
- 接口：`NavSummary`、`QualityIssue`、`connect_readonly`、`load_etf_codes`、`validate_nav`、`print_report`、`run_quality_check`、`main`。
- 输入：只读数据库连接、ETF代码和净值记录。
- 输出：质量汇总与问题报告；不修复、不写回数据。
- 数量对账：ETF数、净值总行数、唯一日期数、有效记录数、异常记录数、缺失字段数、覆盖起止日；数据库前后行数/哈希必须不变。
- 风险：0值、缺失值、非正净值和重复键按规则区分；不得自动填补。
- 修改前检查：净值主设计、daily_nav schema和只读测试。

## `src/DT2/validate_dividends.py`
- 职责：只读检查ETF分红记录的日期、金额、代码和覆盖质量。
- 接口：`run_quality_check`、`main`。
- 输入：可选ETF代码集合及分红数据库记录。
- 输出：检查数量和异常报告；不写数据库。
- 数量对账：目标ETF数、分红原始行数、唯一事件数、有效/异常/重复数和覆盖区间；数据库前后记录数必须相同。
- 风险：未采到事件不能推断历史完整；分红质量检查不等于复权完整性证明。
- 修改前检查：分红采集设计、细分3.3公司行为设计和相关测试。
