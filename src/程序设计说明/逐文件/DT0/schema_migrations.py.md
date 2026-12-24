# 程序设计说明：`src/DT0/schema_migrations.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/DT0/schema_migrations.py`
- 职责：维护持久化、幂等的Schema迁移台账，并校验迁移内容校验和。
- 接口：`initialize_schema_migrations(conn)`、`record_sse_hkex_schema_migration(conn)`。
- 输入：SQLite连接、迁移标识/版本及迁移校验信息。
- 输出/副作用：向迁移台账记录迁移；重复相同迁移不应重复登记，校验和不匹配应失败关闭。
- 数量变化：迁移执行前记录台账行数；首次执行最多增加对应迁移记录，幂等重跑增加0行；业务表数据不应被本台账函数改写。
- 风险：迁移标识和校验和不可静默复用；失败不允许伪报成功。
- 修改前检查：细分0.2、迁移调用点、`test_schema_migrations.py`。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。


## 2026-12-24 指数行情质量Schema迁移台账补充（待实现）

在现有SSE/HKEX迁移台账基础上，增加独立的指数行情质量状态迁移标识及内容校验和。迁移台账只记录Schema迁移，不执行历史行情复核。

目标要求：
- 新增唯一migration_id，例如`2026-12-24-index-quote-quality-review-v1`；最终ID以实现前确认的迁移规范为准。
- 迁移名称和checksum必须覆盖批次、行情主表、来源审计表允许状态/默认值及历史数据保留策略。
- 已存在相同ID时，名称和checksum完全匹配才幂等返回；不匹配必须失败关闭。
- 迁移记录只能在指数行情Schema迁移成功、数量/哈希/外键/完整性检查通过后写入。
- 不得在该迁移中把历史PENDING_CALENDAR改成VALID或PENDING_REVIEW。
- 关联调用方：DT0/dt0_2_init_db.py；关联测试：test_schema_migrations.py、test_legacy_index_database_migration.py。

## 2026-12-24 指数行情质量Schema迁移台账补充（待实现）

在现有SSE/HKEX迁移台账基础上，增加独立的指数行情质量状态迁移标识及内容校验和。迁移台账只记录Schema迁移，不执行历史行情复核。

目标要求：
- 新增唯一migration_id，例如2026-12-24-index-quote-quality-review-v1；最终ID以实现前确认的迁移规范为准。
- 迁移名称和checksum必须覆盖批次、行情主表、来源审计表允许状态/默认值及历史数据保留策略。
- 已存在相同ID时，名称和checksum完全匹配才幂等返回；不匹配必须失败关闭。
- 迁移记录只能在指数行情Schema迁移成功、数量/哈希/外键/完整性检查通过后写入。
- 不得在该迁移中把历史PENDING_CALENDAR改成VALID或PENDING_REVIEW。
- 关联调用方：DT0/dt0_2_init_db.py；关联测试：test_schema_migrations.py、test_legacy_index_database_migration.py。


## 2026-12-24 指数批次复核日志表迁移补充（待实现）
- 指数行情质量状态迁移同时创建追加式`index_quote_batch_reviews`复核日志表。
- 迁移checksum覆盖质量状态约束/默认值、复核日志字段/外键、原历史数据保留策略。
- 迁移成功后该表初始记录数必须为0；不得在Schema迁移中写入历史批次复核结果或修改历史质量状态。
- migration_id名称以实现前定稿为准；相同ID/checksum幂等，不匹配失败关闭。

## 2026-12-24 指数质量迁移台账实现更新

新增接口：`record_index_quote_quality_schema_migration(conn)`。

- migration_id：`2026-12-24-index-quote-quality-review-v1`。
- checksum覆盖批次默认值/允许状态、行情和审计记录允许状态、追加式复核日志表及历史数据保留策略。
- 只有确认批次表默认值、两张行情表PENDING_REVIEW状态和复核日志表存在后才登记VERIFIED。
- 重复登记幂等；同一migration_id的名称或checksum不一致时失败关闭。
- 该函数只记录已完成Schema迁移，不修改任何历史行情质量状态，不执行批次复核。
