# 程序设计说明：`src/main.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/main.py`

- 职责：基金轮动V2.0统一流程编排入口。读取`config/pipeline.json`，根据各阶段开关调用数据库初始化、ETF基础资料初始化、历史/当日行情采集、净值采集与检查、指标等阶段。
- 主要类型/接口：ExecutionConfig、HistoryConfig、PipelineConfig；`load_pipeline_config`、`_invoke_cli`、`_run_stage`、`_init_database`、`_seed_etfs`、`_import_historical_quotes`、`_import_historical_nav`、`_import_today_quotes`、`_import_today_historical_quotes`、`_fetch_latest_nav`、`_fetch_latest_official_nav`、`_validate_nav_quality`、`_calculate_technical_indicators`、`_fetch_dividends`、`_not_implemented`、`main`。
- 输入：`config/pipeline.json`的阶段开关、历史起始日期和各阶段参数；各子程序的CLI接口。
- 输出/副作用：按配置顺序启动子模块，子模块可能联网、写数据库或输出报告；主入口本身主要负责编排、参数传递和失败处理。
- 数量对账：记录配置启用阶段数、实际调用阶段数、成功阶段数、失败/跳过/未实现阶段数；每个阶段单独记录其输入输出数量。不得把阶段数当作行情行数，也不得只报告总流程成功而隐藏某阶段失败。
- 风险边界：整数1表示执行、0表示跳过（以当前实现为准）；未实现阶段必须明确提示，不得假报成功。主入口不得绕过子模块自己的质量审计、限流或数据库安全闸门。
- 修改前检查：`doc/`各阶段主设计、`config/pipeline.json`、被调用子模块的程序设计说明，以及主流程测试。
- 测试要求：使用测试数据库和mock子流程；验证开关组合、调用顺序、阶段失败传播和跳过行为。若测试会调用真实网络或数据库写入，必须明确隔离。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。
