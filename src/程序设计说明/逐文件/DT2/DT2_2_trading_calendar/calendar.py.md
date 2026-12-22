# 程序设计说明：`src/DT2/DT2_2_trading_calendar/calendar.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/DT2/DT2_2_trading_calendar/calendar.py`
- 职责：官方交易日历Schema、来源文档、版本导入/复核/撤销、日期查询及历史审计联动。
- 接口：`CalendarValidation`、`initialize_trading_calendar_schema`、`import_official_calendar`、`verify_calendar_version`、`revoke_calendar_version`、`validate_quote_calendar`、`validate_and_update_quote_audit`等。
- 输入：SQLite连接、市场代码、版本、日期覆盖、逐日标记、官方URL、文件名、SHA和人工复核信息。
- 输出/副作用：日历版本/日期/来源文件/历史审计表写入或状态变更。
- 数量对账：导入自然日数必须等于覆盖区间逐日标记数；来源文档登记数与各自哈希逐一核对；替代/撤销前后受影响行情审计行数必须可追溯。
- 风险：官方域名检查不等于公告内容已人工核实；版本操作必须保留历史。当前日历不作为行情和指标的强制前置闸门，不得擅自恢复旧强制依赖。
- 修改前检查：细分2.1/2.2、细分1.0/3.0当前交易日规则、`test_trading_calendar.py`、`test_index_calendar.py`。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。
