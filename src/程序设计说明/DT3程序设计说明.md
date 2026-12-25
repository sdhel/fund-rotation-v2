# DT3 程序设计说明

扫描基准：`38d915a`。DT3负责技术指标纯计算、输入质量、来源验证、公司行为审计、指标批次存储及盘中模拟。ETF正式指标必须经过行情来源验证和公司行为复权完整性闸门；INDEX独立处理价格类指标，不套用ETF复权。

## `src/DT3/__init__.py`
- 职责：DT3包标识，无独立业务流程和副作用。

## `src/DT3/DT3_1_indicators/__init__.py`
- 职责：公开导出指标包API。修改导出符号时检查所有导入方；无独立数据量。

## `src/DT3/DT3_1_indicators/dt3_1_1_core.py`
- 职责：无数据库/网络副作用的纯指标公式引擎。
- 类型：Result、OHLCBar、DividendEvent、ShareChangeEvent。
- 公式：Mean/STDEV/Return_N/MA/EMA/MACD/KDJ/RSI/BIAS/BOLL/ATR/波动率/最大回撤/平均成交额/基础分红和复权函数。
- 输入输出：价格/OHLC/成交额/事件序列及显式周期参数，输出Result或计算序列。
- 数量对账：输入序列长度、有效样本数、预热长度、输出状态/数值分别记录；无效输入不得被0替代。
- 风险：纯函数不负责验证来源真实性；周期/平滑参数必须由调用方明确传入。
- 修改前检查：细分3.1公式清单、所有调用适配器及V3.2公式测试。

## `src/DT3/DT3_1_indicators/dt3_1_2_quality.py`
- 职责：ETF/INDEX区分的OHLCV交易日输入质量检查。
- 接口：`BarQuality`、`validate_ohlcv_sessions`。
- 输入：OHLCBar序列和instrument_type。
- 输出：逐日质量状态及原因。
- 数量对账：输入bar数=VALID数+INVALID数（如存在其他状态须单列）；ETF检查成交量/成交额，INDEX价格类质量不要求ETF换手字段。
- 风险：质量通过不代表来源审计通过。
- 修改前检查：细分3.0、verified_runner和INDEX runner测试。

## `src/DT3/DT3_1_indicators/dt3_1_4_quality_repository.py`
- 职责：追加式保存输入质量批次和逐日质量结论。
- 接口：`InputQualityRecord`、`initialize_quality_schema`、`save_input_quality_batch`。
- 输入：批次标识、逐日BarQuality记录。
- 输出/副作用：SQLite质量审计表写入。
- 数量对账：输入质量记录数、成功保存数、重复/拒绝数；批次计数必须与逐日审计明细可对账。
- 风险：追加式审计不应覆盖历史质量判断。
- 修改前检查：schema.py、DT0初始化和质量仓储测试。

## `src/DT3/DT3_1_indicators/dt3_1_10_config_loader.py`
- 职责：加载并校验正式V3.2指标参数配置。
- 接口：MACDParameters、VolatilityParameters、AmountParameters、ETFTechnicalParameters、`load_formal_technical_config`。
- 输入：`config/indicator_parameters.json`。
- 输出：经过周期/参数范围校验的正式配置对象。
- 数量对账：配置节数、字段数、通过校验数、缺失/非法字段数；不处理行情记录。
- 风险：不得自行填入未经用户确认的周期或阈值。
- 修改前检查：细分3.1参数表、runner参数结构和配置测试。

## `src/DT3/DT3_1_indicators/dt3_1_7_runner.py`
- 职责：在已提供数据和参数下编排ETF/INDEX批量纯计算，不自行加载数据库或网络数据。
- 接口：MACDConfig、FormalTechnicalConfig、TechnicalInput、IndexTechnicalConfig、IndexTechnicalInput及对应内部批量计算器。
- 输入：有效/带状态的行情样本、运行身份和显式参数。
- 输出：IndicatorObservation列表及运行元数据。
- 数量对账：输入日期数、有效段数、预热日期数、可计算指标数、不可计算状态数和观察结果数分别统计；不同指标的结果条数不能简单视为行情bar数。
- 风险：unchecked内部函数不能绕过正式来源闸门作为生产入口。
- 修改前检查：core.py、quality.py、specialized.py及指标runner测试。

## `src/DT3/DT3_1_indicators/dt3_1_8_specialized.py`
- 职责：将纯指标公式适配到有效交易日连续段，并执行复权事件完整性/份额基准验证。
- 接口：MACD/KDJ/RSI/ATR/BOLL/波动率/平均成交额交易日适配器、`dividend_adjusted_prices_verified`、`dividend_yield_12m_current_share_basis`。
- 输入：行情bar、逐日质量、指标周期、分红/份额事件和完整性证明。
- 输出：按有效连续段计算的指标结果或严格失败。
- 数量对账：原始bar数、VALID bar数、连续段数、重置/预热数、输出数；公司行为事件数需按类型、as_of过滤、份额基准验证结果分别统计。
- 风险：同日分红与份额变化顺序不明时阻断；事件历史不完整不得复权。
- 修改前检查：细分3.1、3.3和连续性/复权测试。

## `src/DT3/DT3_1_indicators/dt3_1_9_dividends.py`
- 职责：按当前份额基准计算年度分红总额、CV和连续性。
- 接口：AnnualDividendTotals、`annual_dividend_totals_current_share_basis`、`dividend_cv_from_verified_events`、`dividend_continuity_verified`。
- 输入：已验证分红事件、份额变动事件、历史覆盖状态和统计日期。
- 输出：年度分红统计及完整性状态。
- 数量对账：事件原始数、as_of内有效事件数、份额链匹配数、年度覆盖数、可计算年度数；缺失完整性证明的年份不得当作0分红。
- 风险：近三个完整自然年度统计必须保证份额基准一致。
- 修改前检查：细分3.1/3.3和分红统计测试。

## `src/DT3/DT3_1_indicators/dt3_1_5_adjustment_repository.py`
- 职责：现金分红和份额变动调整因子的旧式/兼容审计持久化入口；当前旧写入接口已受限/禁用，不能作为可信来源生成器。
- 接口：AdjustmentAuditRecord、`save_adjustment_event_batch`。
- 输入：调整事件审计记录。
- 输出/副作用：历史调整审计Schema写入路径；当前公开写入行为以源码中的禁用保护为准。
- 数量对账：尝试写入数、被拒绝数、实际保存数必须分别报告；禁用状态下实际新增应为0。
- 风险：不得将调用方提供的因子直接当作可信复权证据。
- 修改前检查：细分3.3、adjustment_provenance.py及legacy禁用测试。

## `src/DT3/DT3_1_indicators/dt3_1_6_adjustment_provenance.py`
- 职责：追加式保存原始来源快照、历史覆盖证明和可信规范事件，并独立复核因子。
- 接口：快照保存、coverage保存/查询、previous close引用核验、可信事件保存、独立计算核验、冲突检测、可信事件加载。
- 输入：来源ID、原始payload及SHA、事件字段映射、公告日期、事件日期、份额基准、前收盘引用、覆盖区间及证据。
- 输出/副作用：来源快照、coverage、verified events等审计表；存在SQLite写入和只读复核。
- 数量对账：原始来源快照数、coverage记录数、有效完整coverage数、候选事件数、字段匹配数、公式复核通过数、冲突数、加载事件数逐层对账。零事件不等于完整历史。
- 风险：现金分红和份额变化coverage必须分别完整；份额变化必须有统一起始份额锚点；跨来源冲突策略当前仍严格失败关闭，不能擅自放宽。
- 修改前检查：细分3.3、来源接口现状、所有provenance测试。

## `src/DT3/DT3_1_indicators/dt3_1_3_repository.py`
- 职责：追加式保存指标运行批次、指标观察结果和公式版本。
- 接口：IndicatorRun、IndicatorObservation、`initialize_indicator_schema`、`save_indicator_batch`。
- 输入：运行身份、公式版本、参数、输入区间、来源引用和观察结果。
- 输出/副作用：SQLite指标审计/结果表写入。
- 数量对账：输入观察数、有效结果数、不可计算状态数、实际保存数和批次计数；保存数不得脱离结果明细计数。
- 风险：追加式批次不覆盖历史；旧指标表不能被误当作V3.2结果。
- 修改前检查：细分3.1、schema.py和repository测试。

## `src/DT3/DT3_1_indicators/dt3_1_11_schema.py`
- 职责：协调初始化V3.2质量、指标、复权来源审计Schema。
- 接口：`initialize_v32_schema(conn)`。
- 输入：SQLite连接。
- 输出/副作用：调用各repository/provenance的Schema初始化。
- 数量对账：初始化前后表/索引/触发器数量，新增对象数和已存在跳过数；幂等重跑新增应为0。
- 风险：Schema初始化不代表数据已采集或已验证。
- 修改前检查：各repository和DT0初始化。

## `src/DT3/DT3_1_indicators/dt3_1_12_verified_runner.py`
- 职责：ETF数据库行情输入来源/质量闸门及正式指标入口。
- 接口：`_verified_source_ref`、`calculate_etf_technical_batch_from_db`。
- 输入：数据库连接、ETF代码、as_of日期、运行ID和正式参数。
- 输出/副作用：读取daily_quotes与来源审计；核验通过后应进入复权/指标链路。当前ETF正式复权计算入口仍关闭，来源核验通过后会因未接通复权而阻断。
- 数量对账：候选行情数、有效行情数、来源审计匹配数、SHA匹配数、主表一致数、冲突/拒绝数和最终可放行数。
- 风险：来源通过不等于复权完整；不得把未复权行情保存为正式ETF指标。
- 修改前检查：细分3.1/3.3、adjustment_provenance和verified runner测试。

## `src/DT3/DT3_2_index_indicators.py`
- 职责：INDEX独立数据库指标计算入口。
- 接口：`_verified_index_source_ref`、`_load_verified_index_bars`、`calculate_and_save_index_technical_batch_from_db`。
- 输入：指数代码、as_of日期、运行ID和显式参数；行情bar必须从数据库读取，不接受调用者传入伪造bar/来源标记。
- 输出/副作用：读取index_master、daily_index_quotes和指数审计，核验后追加保存INDEX指标批次。
- 数量对账：指数行情候选数、有效OHLC数、来源审计匹配数、冲突/无效数、可计算日期数、指标观察数、实际保存数。
- 风险：INDEX不使用ETF成交额、分红收益或公司行为复权；当前首版指标范围以细分3.2为准，不接入评分。
- 修改前检查：细分3.2、DT1指数审计及INDEX runner测试。

## `src/DT3/calculate_indicators.py`
- 职责：历史ETF指标旧入口/兼容模块，提供历史行情读取、指标计算和旧保存接口；当前正式CLI和旧保存路径已禁用，不能作为生产指标写入入口。
- 接口：`load_quote_history`、`calculate_kdj`、`calculate_one`、`save_indicators`、`main`。
- 输入：历史行情数据和指标参数。
- 输出/副作用：读取历史行情；旧写入/CLI受禁用保护。
- 数量对账：加载行情行数、质量过滤数、计算结果数、禁用保存尝试数、实际写入数；正式路径禁用时写入数必须为0。
- 风险：不得绕过verified_runner及ETF复权闸门。
- 修改前检查：细分3.1/3.3、盘中调用方和legacy禁用测试。

## `src/DT3/calculate_intraday_indicators.py`
- 职责：读取正式历史日线和当日realtime_quotes快照，在内存构造模拟日bar并计算盘中指标。
- 接口：IntradaySnapshot、`select_latest_valid_snapshot`、`load_intraday_snapshots`、`validate_snapshot`、`build_simulated_quotes`、`calculate_intraday_indicators`、`main`。
- 输入：交易日期、实时快照、历史日线。
- 输出：内存中的模拟行情和指标，不写daily_quotes或正式indicators。
- 数量对账：ETF代码数、实时快照候选数、时间校验通过数、被拒绝数、模拟bar数、计算结果数；数据库前后行数不变。
- 风险：模拟14:45数据不是历史真实14:45数据；快照时间、时区和市场交易状态必须核验。
- 修改前检查：盘中指标设计、intraday_indicator_adapter和连续性测试。

## `src/DT3/intraday_indicator_adapter.py`
- 职责：对模拟盘中bar按质量连续段计算指标，复用calculate_indicators的单ETF算法。
- 接口：`_valid_etf_row`、`calculate_simulated_one`。
- 输入：历史DataFrame和模拟行情行。
- 输出：模拟指标记录。
- 数量对账：输入bar数、有效bar数、连续段数、重置数、可计算指标数和结果数。
- 风险：无效行情必须重置计算历史；不得将模拟结果保存为正式指标。
- 修改前检查：calculate_indicators、盘中主设计和连续性测试。

## `src/DT3/simulate_intraday_prices.py`
- 职责：获取最新可得价格并在内存构造模拟14:45行情，用于受控功能测试。
- 接口：`build_snapshot_from_latest_quote`、`run_simulation`、`main`。
- 输入：最新腾讯报价、历史日线和ETF配置。
- 输出：模拟快照/指标结果或测试报告；不保存realtime_quotes、daily_quotes或正式indicators。
- 数量对账：ETF数、成功报价数、时间/质量有效数、模拟数、计算成功数；数据库前后数量不变。
- 风险：市场收盘后取得的收盘价不能冒充14:45真实快照；不得用于历史回测。
- 修改前检查：盘中模拟主设计及全部盘中测试。

## `src/DT3/calculate_indicators.py`与盘中模块的共享约束
- 历史指标公式与盘中模拟可复用，但正式数据写入闸门必须独立。
- 任何盘中模拟数据均不得进入正式日线表或正式指标表。


## DT3_1指标子模块统一编号

本目录下12个普通指标模块统一采用 `dt3_1_N_职责.py` 命名。完整旧名→新名映射及职责顺序以细分3.3第10.10节为准。Python固定包入口 `__init__.py` 保留；测试文件保留 `test_*.py` 发现规则。此处目标路径须在重命名完成后与源码和逐文件说明实际路径一致。


## 2026-12-25 INDEX历史批次质量闸门

`src/DT3/DT3_2_index_indicators.py`的正式数据库入口逐日核验整个历史行情区间，并检查每一份跨批次审计副本所属批次：采集状态须为SUCCESS/PARTIAL、批次质量须为VALID、保存审计数与拒绝凭证数须对账、拒绝数必须为0、原始行数恒等式必须成立。主表行情、逐行质量、SHA及重复副本一致性同时检查。任一历史bar或审计副本未通过，整个指标批次失败关闭，且入口不自动复核或改写质量状态。

对应回归测试：`src/test/test_index_verified_runner.py`；逐文件测试说明：`src/程序设计说明/逐文件/test/test_index_verified_runner.py.md`。测试结果以GitHub Actions最新运行记录为准。INDEX正式参数尚未评审，不得接入正式评分或交易决策。
