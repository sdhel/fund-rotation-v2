# 程序设计说明：`src/DT3/DT3_1_indicators/schema.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

## `src/DT3/DT3_1_indicators/schema.py`
- 职责：协调初始化V3.2质量、指标、复权来源审计Schema。
- 接口：`initialize_v32_schema(conn)`。
- 输入：SQLite连接。
- 输出/副作用：调用各repository/provenance的Schema初始化。
- 数量对账：初始化前后表/索引/触发器数量，新增对象数和已存在跳过数；幂等重跑新增应为0。
- 风险：Schema初始化不代表数据已采集或已验证。
- 修改前检查：各repository和DT0初始化。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。


## 2026-12-22 设计修订：来源凭证与覆盖证明Schema（待实现）

依据细分3.3第10节，目标Schema需要支持：
- 原始响应字节BLOB、原始字节SHA-256、content_type、charset/encoding、字节长度和来源文档版本；
- 来源无关的canonical_event_key及规范化事件字段；
- 覆盖请求区间、接口版本、请求参数、分页/游标完整性、来源历史能力、原始响应引用和数量对账；
- 正式来源选择与候选来源差异审计的区分。

迁移要求：
1. 只采用增量DDL；不得删除或重建旧表。
2. 旧TEXT凭证不回填伪造BLOB，不把旧文本哈希改称原始字节SHA。
3. 原有追加式触发器和历史记录必须保留；新表/新列同样需满足追加式审计约束。
4. 新写入的原始凭证必须在事务中保证BLOB、SHA、长度和元数据一致。
5. Schema初始化必须幂等。记录迁移前后表、列、索引、触发器数量；重复初始化新增对象数必须为0。
6. 本设计尚未实现前，不能把现有TEXT字段描述为字节级原始凭证，也不能声称现有coverage evidence已达到完整性证明要求。


## 2026-12-22 第二阶段Schema设计（待实现）

依据细分3.3第10.9节，下一阶段 `initialize_v32_schema()` 所调用的adjustment provenance初始化需增量增加：

1. 来源快照表增加可空列：`raw_payload_bytes BLOB`、`raw_payload_encoding`、`content_type`、`byte_length`、`hash_basis`、`credential_level`。旧行新增列必须保持NULL。
2. 新增追加式 `indicator_adjustment_coverage_contracts`，保存查询区间、接口版本/标识、脱敏参数及哈希、来源能力依据、分页策略/终止状态、响应页数、返回/解析/有效/无效/重复/唯一数量及initial_share_basis证据引用。
3. 新增追加式 `indicator_adjustment_coverage_responses`，逐页保存cursor链、terminal标志、原始响应BLOB、SHA、长度、内容类型、编码和返回记录数。
4. 新表必须具备外键、唯一约束、必要索引及UPDATE/DELETE拒绝触发器；初始化幂等。
5. 不删除/重建旧表，不回填旧BLOB，不修改既有记录。初始化测试应分别统计表、列、索引、触发器，第二次初始化新增对象数为0。

本说明是设计目标，不代表Schema已经存在；修改schema.py前必须先读取provenance实现和所有相关测试。
