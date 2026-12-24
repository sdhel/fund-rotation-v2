# 程序设计说明：`src/DT1/DT1_0/index_quote_audit.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/DT1/DT1_0/index_quote_audit.py`
- 职责：指数日线行情主表、批次和来源审计；与ETF行情表分离。
- 接口：`IndexQuoteRecord`、`IndexQuoteRejection`、`initialize_index_quote_schema`、`upsert_index_master`、`save_index_quote_batch`。
- 输入：指数代码、实际行情日期、OHLC候选及来源批次信息。
- 输出/副作用：index_master、daily_index_quotes及指数审计记录。
- 数量对账：指数请求数→原始返回行→带日期行→有效OHLC/无效OHLC→重复/冲突→审计行→主表新增/更新；INDEX不要求ETF成交量/成交额。
- 风险：重复日期批次应在写入前阻断；冲突不能覆盖已有行情；无行情不补bar。
- 修改前检查：细分1.10、指数来源规则、`test_index_quote_audit.py`和INDEX指标闸门。


## `src/DT1/DT1_0/index_quote_audit.py`（审计补充）
- 质量状态区分VALID与INVALID；缺失/异常OHLC必须留存日期和原因。批次重复日期应在任何写入前拒绝。
- 逐行审计数、批次接收数、主表保存数和唯一指数日期数是不同口径，必须分别对账。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。

## 2026-12-24 质量状态管理设计补充（待实现）

### 状态分层
- 采集执行状态SUCCESS/FAILED只描述请求与保存流程。
- 行情记录质量：VALID、INVALID、PENDING_REVIEW。
- 来源审计结果：PASS、FAIL、PENDING_REVIEW。
- 批次质量：VALID、INVALID、PENDING_REVIEW。
- 历史PENDING_CALENDAR作为兼容状态保留，不作为新批次默认状态或当前日历闸门。
- 新批次质量初始值为PENDING_REVIEW；不得因ingestion_status=SUCCESS直接推导VALID。

### 批次验收输入与对账
- 输入包括批次请求区间/来源元信息、原始行计数、解析后的行情候选、拒绝项、逐行来源凭证、主表既有/新增结果。
- 分别核对raw rows、可解析候选、有效OHLC、无效OHLC、拒绝/重复/冲突数、审计行数、主表新增数、主表已存在且匹配数。各指标单位和定义不同，不可直接相加或相互替代。
- 每条来源记录必须可追溯到batch_id、index_code、trade_date、source_record_ref及原始JSON；哈希须按明确hash_basis复核。
- INDEX只执行OHLC质量规则，不套用ETF成交量/成交额要求。

### VALID / INVALID / PENDING_REVIEW
- VALID：所有适用数量关系可解释；有效OHLC通过；来源凭证及哈希可验证；审计与主表一致；同一指数日期的所有跨批次审计副本均已核验且无未解释差异；无未解释拒绝/冲突。
- INVALID：存在明确OHLC错误、来源数据冲突、哈希不匹配、主表不一致或明确数量矛盾。
- PENDING_REVIEW：证据缺失、核验未执行或结果不确定。不得作为有效指标输入。
- 官方交易日历不属于批次VALID的强制条件；交易日状态依据细分1.10第10节，不得用缺失行情推断CLOSED。

### 历史复核及副本保留
- 历史PENDING_CALENDAR必须逐批复核，禁止批量状态更新。
- 同一指数/日期的重复审计凭证必须全部保留；原始JSON/哈希及规范化行情完全一致时，可视为重复采集证据而非主表重复bar；存在无法解释差异时阻断。
- 记录、来源审计、批次三个层级分别判定，任何一层VALID不得自动推出其他层VALID。
- 历史状态复核在专门程序、事务边界、审计留痕、回滚策略及测试完成前只允许只读盘点；不在本模块初始化或普通采集时自动迁移历史状态。

### 实施与测试边界
- 本说明是目标设计，不代表当前源码已实现。修改前重新读取本说明、细分1.10、当前源码、Schema、调用方及测试。
- 测试至少覆盖默认PENDING_REVIEW、全部通过转VALID、明确失败转INVALID、证据不足保持PENDING_REVIEW、数量对账、SHA校验、主表匹配、跨批次重复副本一致/冲突、保留审计凭证和事务回滚。
- 本文件当前接口清单不因本补充自动增加函数；具体接口需在读取源码后设计确认。


## 2026-12-24 Schema与质量状态迁移补充（待实现）

- 新批次质量状态显式初始化为PENDING_REVIEW；采集SUCCESS/PARTIAL仅表示采集执行结果。
- `daily_index_quotes`、`index_quote_ingestion_records`的质量CHECK约束需支持PENDING_REVIEW，同时保留历史PENDING_CALENDAR、VALID和INVALID。
- `index_quote_ingestion_batches.quality_status`需有明确允许值和PENDING_REVIEW默认值；历史PENDING_CALENDAR不得由Schema迁移自动改写。
- `ingestion_validation`仍表示解析/接收PASS或REJECTED，不得当作完整来源审计结果。来源审计需结合SHA、规范化行情、主表、批次计数及所有跨批次副本核验。
- SQLite约束迁移须保留全部历史行、主键、外键、索引、触发器和凭证；迁移前后逐表行数及按主键排序的内容哈希必须一致，执行foreign_key_check和integrity_check。
- 新迁移由唯一migration_id/checksum管理，重复初始化幂等；历史质量复核不得混入Schema初始化。
- 历史PENDING_CALENDAR批次须逐批复核；复核程序独立于普通采集，状态写入要保留复核前后状态、证据和数量。具体新程序编号和逐文件说明在编码前确定。

## 2026-12-24 Schema与质量状态迁移补充（待实现）

- 新批次质量状态显式初始化为PENDING_REVIEW；采集SUCCESS/PARTIAL仅表示采集执行结果。
- daily_index_quotes、index_quote_ingestion_records的质量CHECK约束需支持PENDING_REVIEW，同时保留历史PENDING_CALENDAR、VALID和INVALID。
- index_quote_ingestion_batches.quality_status需有明确允许值和PENDING_REVIEW默认值；历史PENDING_CALENDAR不得由Schema迁移自动改写。
- ingestion_validation仍表示解析/接收PASS或REJECTED，不得当作完整来源审计结果。来源审计需结合SHA、规范化行情、主表、批次计数及所有跨批次副本核验。
- SQLite约束迁移须保留全部历史行、主键、外键、索引、触发器和凭证；迁移前后逐表行数及按主键排序的内容哈希必须一致，执行foreign_key_check和integrity_check。
- 新迁移由唯一migration_id/checksum管理，重复初始化幂等；历史质量复核不得混入Schema初始化。
- 历史PENDING_CALENDAR批次须逐批复核；复核程序独立于普通采集，状态写入要保留复核前后状态、证据和数量。具体新程序编号和逐文件说明在编码前确定。


## 历史批次复核程序职责分离（2026-12-24）
- 本文件只负责行情采集时追加批次、主表、逐行来源审计和拒绝凭证。
- 历史批次只读盘点、验收报告及显式状态写入由独立的`src/DT1/DT1_0/index_quote_batch_review.py`负责；不得把历史状态自动更新混入本文件的普通采集保存函数或Schema初始化函数。
- 两个模块共享同一指数行情Schema和来源凭证口径；历史复核日志表由受控Schema迁移创建。

## 2026-12-24 指数质量Schema迁移实现说明更新

当前实现职责和状态：
- 新建数据库时，批次质量默认值为PENDING_REVIEW；批次允许VALID/INVALID/PENDING_REVIEW/PENDING_CALENDAR（历史兼容）。
- daily_index_quotes和index_quote_ingestion_records允许VALID/INVALID/PENDING_REVIEW/PENDING_CALENDAR。
- 初始化时执行受控增量迁移；保留旧批次、行情、审计和拒绝数据，并核对迁移前后内容SHA-256、外键和完整性。
- 新增index_quote_batch_reviews，带batch_id外键；UPDATE/DELETE由触发器拒绝，保证追加式留痕。
- save_index_quote_batch新建批次显式写入PENDING_REVIEW；记录级OHLC状态仍由逐条质量函数判断。
- 目前尚未执行任何真实测试数据库迁移；源码提交不等于用户服务器数据库已迁移。
