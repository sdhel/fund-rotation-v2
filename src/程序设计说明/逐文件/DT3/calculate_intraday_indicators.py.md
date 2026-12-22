# 程序设计说明：`src/DT3/calculate_intraday_indicators.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/DT3/calculate_intraday_indicators.py`
- 职责：读取正式历史日线和当日realtime_quotes快照，在内存构造模拟日bar并计算盘中指标。
- 接口：IntradaySnapshot、`select_latest_valid_snapshot`、`load_intraday_snapshots`、`validate_snapshot`、`build_simulated_quotes`、`calculate_intraday_indicators`、`main`。
- 输入：交易日期、实时快照、历史日线。
- 输出：内存中的模拟行情和指标，不写daily_quotes或正式indicators。
- 数量对账：ETF代码数、实时快照候选数、时间校验通过数、被拒绝数、模拟bar数、计算结果数；数据库前后行数不变。
- 风险：模拟14:45数据不是历史真实14:45数据；快照时间、时区和市场交易状态必须核验。
- 修改前检查：盘中指标设计、intraday_indicator_adapter和连续性测试。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。
