# DT1 程序设计说明

扫描基准：`38d915a`。DT1负责数据请求、解析、标准化、采集审计和数据入库。行情日期以有效且来源审计通过的实际行情记录为准；无行情不补bar，有行情但质量/来源不合格必须保留异常并阻断。

## `src/DT1/__init__.py`
- 职责：DT1包标识，无业务函数、无数据副作用。数量不适用。修改前检查包导入兼容。

## `src/DT1/DT1_0/__init__.py`
- 职责：DT1辅助审计子包标识。无独立流程。数量不适用。

## `src/DT1/acquisition.py`
- 职责：通用日期、日期区间、请求间隔校验及限流错误识别。
- 接口：`validate_date`、`validate_date_range`、`validate_sleep`、`is_rate_limit_error`。
- 输入输出：字符串/数值/异常对象转换为标准化日期、合法间隔或限流判断；纯辅助函数，不联网、不写库。
- 数量变化：不处理业务记录；输入参数数不等于采集记录数。
- 注意：识别限流后由调用方停止后续请求；本模块不重试、不绕过访问控制。

## `src/DT1/DT1_1_fetch_quotes.py`
- 职责：ETF历史日线行情采集，腾讯为优先源、东方财富作为代码现有的备用路径；解析、审计并保存。
- 主要接口：`to_tx_symbol`、`fetch_from_tencent`、`fetch_from_eastmoney`、`parse_tencent_frame`、`fetch_one_result`、`fetch_one`、`save_quotes`、`main`。
- 输入：ETF代码、起止日期、请求间隔；外部行情DataFrame。
- 输出/副作用：规范化QuoteRecord及行情主表/采集审计批次写入；存在网络请求和数据库写入。
- 数量对账：记录ETF请求数、接口返回原始行数、带日期候选行数、解析成功数、有效数、无效数、重复日期数、拒绝数、审计行数、主表新增/更新数。原始行数不必等于有效行数；缺OHLC行不得静默丢弃，应按审计规则保留为无效候选。
- 风险：限流停止；同代码同日期冲突不能覆盖已存在主行情；不得按日历强制跳过无数据日期。
- 修改前检查：细分1.1、行情来源审计、quote_backfill及相关解析/审计测试。

## `src/DT1/DT1_3_quote_audit.py`
- 职责：ETF日线行情批次和逐行来源审计、质量判定及追加式持久化。
- 接口：`QuoteIngestionRecord`、`QuoteIngestionRejection`、`initialize_quote_audit_schema`、`save_quote_ingestion_batch`及内部质量/规范化函数。
- 输入：规范化行情候选、拒绝记录和批次元信息。
- 输出/副作用：批次、逐行审计、拒绝原因及符合规则的daily_quotes记录。
- 数量对账：输入候选数应拆分为接受、拒绝、重复/冲突；核对批次requested/received/persisted计数与逐行审计数、主表新增/更新数。审计记录数不等于主表新增行数。
- 风险：追加式来源指纹不可被后续重复请求覆盖；OHLC/成交量/成交额异常应保留原因。
- 修改前检查：细分1.3/1.4、DT3行情闸门、`test_quote_audit.py`。

## `src/DT1/DT1_0/index_quote_audit.py`
- 职责：指数日线行情主表、批次和来源审计；与ETF行情表分离。
- 接口：`IndexQuoteRecord`、`IndexQuoteRejection`、`initialize_index_quote_schema`、`upsert_index_master`、`save_index_quote_batch`。
- 输入：指数代码、实际行情日期、OHLC候选及来源批次信息。
- 输出/副作用：index_master、daily_index_quotes及指数审计记录。
- 数量对账：指数请求数→原始返回行→带日期行→有效OHLC/无效OHLC→重复/冲突→审计行→主表新增/更新；INDEX不要求ETF成交量/成交额。
- 风险：重复日期批次应在写入前阻断；冲突不能覆盖已有行情；无行情不补bar。
- 修改前检查：细分1.10、指数来源规则、`test_index_quote_audit.py`和INDEX指标闸门。

## `src/DT1/DT1_10_fetch_indices.py`
- 职责：读取`config/indices.json`并采集腾讯指数历史OHLC。
- 接口：`load_indices_config`、`parse_tencent_index_frame`、`fetch_index_frame`、`run_collection`、`main`。
- 输入：指数配置、代码/来源symbol、日期区间。
- 输出/副作用：外部接口请求、指数行情审计批次及指数主行情写入。
- 数量对账：配置指数数、实际请求数、每指数原始返回行数、带日期候选行数、有效OHLC数、无效OHLC数、重复日期数、保存审计行数和主表写入数逐层核对。不得把缺失日期补成零值或虚构bar。
- 风险：无效OHLC保留日期并标记INVALID；请求失败/限流停止；指数表不得混入ETF表。
- 修改前检查：细分1.10、index_quote_audit及指数采集测试。

## `src/DT1/quote_backfill.py`
- 职责：按自然日分段生成补采区间，并只在审计、原始行计数和主表完全一致时判断某段可安全跳过。
- 接口：`iter_date_chunks`、`completed_chunk_exists`及内部数值/主表匹配函数。
- 输入：起止日期、chunk_days、SQLite连接、ETF代码。
- 输出：连续闭区间日期段；只读返回是否满足严格完成条件。
- 数量对账：请求自然日总数应由不重叠分段覆盖；每段核对原始行、审计行、拒绝行、有效行及主表匹配数。数量或内容无法解释时不得跳过。
- 风险：分段是接口请求控制，不是交易日判断；不依赖日历表。
- 修改前检查：细分1.1、`test_quote_backfill.py`。

## `src/DT1/fetch_dividends.py`
- 职责：按ETF代码/年度获取历史现金分红，标准化日期、代码和每份金额后写入分红表。
- 接口：`normalize_date`、`normalize_code`、`parse_cash_per_unit`、`load_etf_codes`、`fetch_year_records`、`save_distribution_records`、`main`。
- 输入：ETF基础代码、年份和外部数据源响应。
- 输出/副作用：网络请求及分红记录写入。
- 数量对账：ETF请求代码数、年度请求数、原始分红行数、有效事件数、日期/金额无效数、重复事件数、保存新增/更新数必须分别统计；空返回不证明该年度无分红。
- 风险：限流停止；金额单位和每份份额基准必须保留来源口径；当前采集数据不能自动视为复权完整性证明。
- 修改前检查：细分1分红数据设计、细分3.3公司行为设计、分红测试。

## `src/DT1/fetch_index_weights.py`
- 职责：CSI 000922官方权重采集命令包装器。
- 接口：`main`；调用`index_weights`中的Schema初始化和采集函数。
- 输入：当前采集配置/数据库连接。
- 输出/副作用：单次官方采集尝试、审计批次和可能的权重快照。
- 数量对账：请求次数、返回文件数、解析证券数、有效权重数、拒绝数、保存明细数分别记录；BLOCKED时保存审计结果但有效权重明细应为0。
- 风险：不得枚举猜测URL、绕过403或重复重试；失败不能描述成取得权重。
- 修改前检查：细分1.2权重采集设计、`test_index_weights.py`。

## `src/DT1/index_weights.py`
- 职责：解析官方指数权重文件，建立权重快照/采集审计Schema并保存采集结果。
- 接口：`ParsedWeightFile`、`CollectionResult`、`initialize_index_weight_schema`、`parse_weight_excel`、`collect_latest_weight_snapshot`。
- 输入：官方响应、Excel文件字节、指数/日期/来源信息。
- 输出/副作用：网络请求、原始文件哈希、权重快照和成分明细保存。
- 数量对账：下载尝试数、下载文件数、解析行数、有效证券数、权重和、无效/重复证券数、明细保存数；解析成功不代表权重日期/官方来源已经通过验收。
- 风险：访问受限立即审计并停止；不猜URL、不循环重试；不同文件哈希不能静默覆盖同日快照。
- 修改前检查：细分1.2、权重数据验收状态、`test_index_weights.py`。

## `src/DT1/fetch_nav.py`
- 职责：从腾讯接口读取ETF最新单位净值、IOPV和行情时间，当前版本只查询展示。
- 接口：`normalize_code`、`parse_float`、`parse_tencent_line`、`fetch_nav`、`load_etf_codes`、`main`。
- 输入：ETF代码和腾讯返回文本。
- 输出/副作用：网络读取和控制台展示；当前不写daily_nav。
- 数量对账：基础ETF代码数、请求批次、成功解析数、缺失/无效字段数、返回记录数；数据库前后行数必须不变。
- 风险：不得误把展示结果写入历史净值表；IOPV与单位净值不可混淆。
- 修改前检查：净值采集主设计及净值相关测试。

## `src/DT1/fetch_nav_history.py`
- 职责：采集ETF历史净值，规范化日期和净值字段并保存daily_nav。
- 接口：`normalize_nav_date`、`parse_nav_value`、`load_etf_codes`、`fetch_one_etf`、`save_nav_records`、`fetch_latest_nav`、`main`。
- 输入：ETF代码、日期范围和历史净值接口响应。
- 输出/副作用：网络请求、daily_nav写入。
- 数量对账：ETF请求数、接口原始行数、日期可解析数、净值有效数、缺失/非正数拒绝数、重复键数、写入新增/更新数和最终覆盖区间。
- 风险：历史净值与日线收盘价不是同一字段；UPSERT更新数不能算作新增行数；限流停止。
- 修改前检查：净值历史主设计、表结构及`validate_nav.py`。

## `src/DT1/fetch_realtime_quotes.py`
- 职责：采集腾讯ETF盘中实时快照，独立写入realtime_quotes。
- 接口：`RealtimeQuote`、`normalize_code`、`parse_tencent_quote`、`load_etf_codes`、`fetch_realtime_quotes`、`save_realtime_quotes`、`main`。
- 输入：ETF代码、腾讯实时行情文本和采集时间。
- 输出/副作用：网络请求及realtime_quotes写入，不覆盖daily_quotes。
- 数量对账：ETF代码数、请求批次、响应行数、代码匹配数、有效快照数、无效/缺失数、保存数；成交量单位手、成交额人民币元。
- 风险：时区和快照时间必须明确；实时快照不得伪装成正式日线。
- 修改前检查：盘中数据主设计、`calculate_intraday_indicators.py`和实时采集测试。

## `src/DT1/seed_etfs.py`
- 职责：读取ETF配置并初始化ETF基础资料。
- 接口：`load_etfs`、`main`。
- 输入：`config/etfs.json`。
- 输出/副作用：读取配置并写入/更新ETF基础信息（具体字段以当前源码为准）。
- 数量对账：配置ETF总数、有效配置数、跳过/拒绝数、数据库新增/更新数和最终主数据代码数。
- 风险：配置持仓状态、代码、交易所不能丢失；重复执行应幂等。
- 修改前检查：ETF配置设计、DT0数据库连接和初始化测试。

## `src/DT1/DT1_0/__init__.py`
- 职责：声明指数行情审计子包；不执行采集、数据库访问或网络请求。数量不适用。
- 修改注意：包导出或路径调整时，检查指数采集器和指标入口的导入路径。

## `src/DT1/DT1_0/index_quote_audit.py`（审计补充）
- 质量状态区分VALID与INVALID；缺失/异常OHLC必须留存日期和原因。批次重复日期应在任何写入前拒绝。
- 逐行审计数、批次接收数、主表保存数和唯一指数日期数是不同口径，必须分别对账。

## 设计补充：市场状态基准指数（2026-12-23）

DT1_10读取的config/indices.json新增两只启用的市场状态参考指数：000001/上证综指/sh000001（CN）和HSI/恒生指数/hkHSI（HK）。配置项可增加role=market_status_reference作为用途标识；现有加载器只校验必需字段，额外用途字段不参与采集参数解析。两只指数仍按普通指数行情流程采集，独立写入指数主表及来源审计表。

基准指数有效行情可作为市场级TRADING证据；无行情不自动视为CLOSED。连续5次独立采集尝试仍无有效行情时保持UNKNOWN并停止该轮请求。当前DT1_10只执行配置驱动的单次历史区间请求，不实现逐日状态表、跨运行失败计数或自动五次重试；如后续需要持久化UNKNOWN状态和失败次数，必须先补充Schema/逐文件设计说明并单独确认。官方日历仍为辅助证据，不成为采集前置条件。


## 2026-12-24 指数行情质量状态管理补充（待实现）

指数审计辅助模块src/DT1/DT1_0/index_quote_audit.py的目标状态管理以细分1.10第11节为准：

- 采集执行SUCCESS/FAILED、单条行情质量VALID/INVALID/PENDING_REVIEW、来源审计PASS/FAIL/PENDING_REVIEW、批次质量VALID/INVALID/PENDING_REVIEW分别表达，不得互相推导。
- 新批次默认PENDING_REVIEW；PENDING_CALENDAR仅作为历史兼容状态，不再是新批次默认值或日历强制闸门。
- 批次VALID须通过数量对账、OHLC、来源凭证及哈希、主表一致性、跨批次同日期审计副本一致性和拒绝项解释等全部适用检查。
- 明确错误/冲突/数量矛盾为INVALID；证据缺失或检查未完成为PENDING_REVIEW；不得把采集SUCCESS直接等同于质量VALID。
- 重复审计凭证追加保留；完全一致的跨批次副本不增加主表bar数量，也不因重复本身判错。
- 历史PENDING_CALENDAR逐批复核，禁止批量更新。没有专门复核程序、事务和审计留痕测试前，只允许只读盘点。
- 官方交易日历不再作为行情批次VALID的强制条件；市场状态按细分1.10第10节规则判定。

上述为目标设计，当前代码实现状态待后续修改与测试确认。不得将本补充描述为已上线功能。

## `src/DT1/DT1_0/index_quote_batch_review.py`（待实现）
- 职责：对历史指数行情批次执行只读盘点、单批次质量验收报告及显式确认后的状态写入；不采集行情、不联网、不初始化Schema。
- 接口/命令：`--list`、`--batch-id`只读；`--apply --batch-id --report-sha256 --confirm`一次只处理一个批次。
- 输出：确定性JSON报告、批次/逐行拟定质量状态、来源审计结论及SHA-256；apply时追加复核日志。
- 数量对账：批次raw/persisted/rejected计数、实际审计/拒绝行、主表匹配、同日跨批次副本分别统计。
- 风险：只读模式不得写库；apply必须显式指定非正式数据库、事务内重算报告并核对SHA；只更新所选批次，原始凭证追加保留。
- 修改前检查：细分1.10第11—13节、细分0.2第8—9节、index_quote_audit、Schema迁移、DT3指标入口和对应测试。

## 历史指数批次复核CLI输出规则（2026-12-25）

历史批次复核工具采用摘要优先的终端输出：`--list`显示精简批次列表，`--batch-id <id>`默认显示单批次验收摘要；仅在显式指定`--full-report`时输出逐条行情、哈希、拒绝凭证和跨批次副本明细。摘要中的report_sha256必须沿用完整报告SHA，不能因展示裁剪而变化。完整JSON可通过shell重定向保存；apply仍在事务内重算完整报告，成功后仅输出精简回执，完整报告保存在追加式复核日志。详细规则见细分1.10第16节及index_quote_batch_review.py逐文件说明第10节。

### 2026-12-25 CLI输出分层实现状态

`index_quote_batch_review.py`已实现默认摘要和显式`--full-report`输出；摘要复用完整报告SHA，验收规则与apply事务逻辑不变。测试已补充，CI尚待核验。
