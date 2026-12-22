# 程序设计说明：`src/DT1/fetch_realtime_quotes.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/DT1/fetch_realtime_quotes.py`
- 职责：采集腾讯ETF盘中实时快照，独立写入realtime_quotes。
- 接口：`RealtimeQuote`、`normalize_code`、`parse_tencent_quote`、`load_etf_codes`、`fetch_realtime_quotes`、`save_realtime_quotes`、`main`。
- 输入：ETF代码、腾讯实时行情文本和采集时间。
- 输出/副作用：网络请求及realtime_quotes写入，不覆盖daily_quotes。
- 数量对账：ETF代码数、请求批次、响应行数、代码匹配数、有效快照数、无效/缺失数、保存数；成交量单位手、成交额人民币元。
- 风险：时区和快照时间必须明确；实时快照不得伪装成正式日线。
- 修改前检查：盘中数据主设计、`calculate_intraday_indicators.py`和实时采集测试。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。
