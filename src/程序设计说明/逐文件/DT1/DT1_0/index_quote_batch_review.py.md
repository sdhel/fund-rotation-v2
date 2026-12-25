# 程序设计说明：`src/DT1/DT1_0/index_quote_batch_review.py`

> 设计基准：main 2026-12-24；新建程序，尚未实现。业务规则以`doc/细分1_收集数据/细分1.10 指数历史行情采集程序设计说明.md`第11—13节为准。

## 1. 职责与边界

独立执行指数行情历史批次质量复核。该程序不采集行情、不访问腾讯/AKShare、不补数据、不运行指标、不初始化Schema；只读模式绝不写数据库。状态写入必须由操作者显式指定单个batch_id、报告SHA-256和确认参数。

程序位置：`src/DT1/DT1_0/index_quote_batch_review.py`。归属DT1指数审计辅助子包，与`index_quote_audit.py`分工：后者负责采集时追加凭证，前者负责历史凭证复核和受控状态写入。

## 2. CLI接口

- `--list`：只读列出所有指数批次及实际审计/拒绝计数。
- `--batch-id <id>`：只读生成单批次确定性验收报告，并检查该批次所有日期的跨批次审计副本。
- `--apply --batch-id <id> --report-sha256 <hash> --confirm`：对单个批次应用复核结果。参数缺失、状态已变化、报告哈希不匹配或批次不在允许复核状态时失败关闭。
- 只读报告输出规范JSON到stdout；报告SHA-256不包含生成时刻等易变字段。
- 不支持一次apply多个批次，不支持自动全量放行。

运行方式：
```bash
.venv/bin/python -m src.DT1.DT1_0.index_quote_batch_review --list
.venv/bin/python -m src.DT1.DT1_0.index_quote_batch_review --batch-id <batch_id>
.venv/bin/python -m src.DT1.DT1_0.index_quote_batch_review --apply --batch-id <batch_id> --report-sha256 <sha256> --confirm
```

## 3. 数据库连接与安全

- 只读模式使用SQLite只读连接（mode=ro），不得使用会创建目录/数据库的普通connect路径；不得调用任何Schema初始化函数。
- apply模式要求显式设置`FUND_ROTATION_DB_PATH`，并拒绝项目默认正式数据库路径；不自动创建数据库。
- apply模式执行`BEGIN IMMEDIATE`，事务内重新读取并重算报告；仅报告SHA与调用参数完全一致时继续。
- 只允许复核quality_status为PENDING_CALENDAR或PENDING_REVIEW的批次。VALID/INVALID批次不在本工具重审范围。
- 只更新所选batch_id的批次和逐行审计状态；主表只更新source_batch_id等于所选batch_id的记录。
- 原始来源JSON、source_record_ref、拒绝记录、批次元信息和其他批次均不得修改或删除。

## 4. 批次验收报告

报告至少包括：
- 报告规则版本、batch_id、index_code、请求区间、来源、采集状态、当前批次质量状态。
- raw_row_count、persisted_record_count、rejected_record_count、实际审计行数、实际拒绝行数及差额。
- 每条来源记录的batch/date、ingestion_validation、当前质量状态、重新计算的OHLC结果、SHA结果、原始来源行与规范化字段一致性、主表匹配、跨批次副本数量及一致性。
- 每条记录拟定状态与原因；拒绝凭证清单及解释状态。
- 批次总判定VALID/INVALID/PENDING_REVIEW、来源审计结论PASS/FAIL/PENDING_REVIEW、所有阻断/待确认原因。
- 确定性report_sha256。

## 5. 验收规则

### 5.1 批次元信息与数量
- index_code必须存在于index_master；batch source_id/source_symbol必须与index_master一致。
- 请求起止日期必须合法且有序；每条批次记录日期须落在请求范围内。
- 实际审计行数必须等于persisted_record_count；实际拒绝行数必须等于rejected_record_count。
- raw_row_count小于审计行数加拒绝行数：INVALID；大于该合计：PENDING_REVIEW；相等才通过数量恒等式。
- ingestion_status必须是SUCCESS或PARTIAL才可能VALID；EMPTY/FAILED或无审计行不得VALID。
- 当前版本任何非零拒绝凭证均判PENDING_REVIEW，待后续建立逐类可证明的拒绝规则，不得自动忽略。

### 5.2 逐行来源凭证
- ingestion_validation必须为PASS。
- source_row_json必须解析为规范化IndexQuoteRecord对象，校验index_code、trade_date、OHLC字段。
- source_record_ref必须等于对完整规范化IndexQuoteRecord JSON文本UTF-8字节计算的SHA-256。该hash_basis不是腾讯HTTP原始响应字节。
- 解析嵌套原始来源行JSON，核对原始date/open/high/low/close与规范化字段；无法解析或字段无法对应为PENDING_REVIEW，明确矛盾为INVALID。
- 按INDEX OHLC规则复核空值、数值类型、有限值、正数及high/low关系。

### 5.3 主表和跨批次副本
- 每条审计记录必须存在daily_index_quotes对应主表行；OHLC一致。
- 主表source_batch_id必须指向该日期实际存在的审计副本，source_record_ref必须与该副本一致。
- 对同一index_code/trade_date读取所有批次副本，核对source_id、source_symbol、请求日期范围、哈希、规范化JSON、OHLC和主表引用。
- 所有副本必须完全一致；内容冲突为INVALID。其他副本尚未复核不影响本批次做一致性检查，但不能因此放行指标；DT3仍检查全部副本所属批次均VALID。
- 不删除、不合并任何重复审计凭证。

### 5.4 结果优先级
- 任一明确OHLC错误、哈希不匹配、主表矛盾、跨批次内容冲突或数量硬矛盾：批次INVALID，来源审计FAIL。
- 无明确失败但证据缺失、原始行无法对应、raw计数差额或存在拒绝记录：批次PENDING_REVIEW，来源审计PENDING_REVIEW。
- 只有全部适用检查通过、每条行情记录均VALID且没有待解释项目：批次VALID，来源审计PASS。
- 采集SUCCESS、ingestion_validation PASS或单条OHLC通过，均不得单独推导批次VALID。

## 6. 状态写入与复核日志

Schema迁移新增追加式`index_quote_batch_reviews`表。apply时：
1. BEGIN IMMEDIATE并重新生成报告。
2. 校验报告SHA、批次当前状态及可复核状态。
3. 更新所选批次的quality_status。
4. 更新该批次每条index_quote_ingestion_records的quality_status/quality_reason。
5. 对source_batch_id等于所选batch_id的daily_index_quotes同步逐行质量状态；不修改其他批次拥有的主表行。
6. 插入复核日志，保存review_id、batch_id、复核时间、前后批次状态、source_audit_status、report_sha256、完整report_json及显式确认标记。
7. 核对更新行数、复核日志、外键；任何失败整体ROLLBACK。

复核日志只追加，不更新或删除。状态写入和日志必须原子提交。已VALID/INVALID批次再次apply默认拒绝。

## 7. 数量核对

只读报告分别输出批次数、批次审计行数、拒绝行数、主表匹配行数、同日跨批次副本数、OHLC有效/无效/待确认行数；不同口径不得混加。只读前后数据库业务表行数与状态必须不变。apply分别输出批次状态更新数、逐行状态更新数、主表状态更新数、复核日志新增数；主表唯一日期数不得因复核变化。

## 8. 关联文件

- 主设计：细分1.10第11—13节；细分0.2第8—9节。
- 采集凭证：`src/DT1/DT1_0/index_quote_audit.py`。
- DB连接：`src/DT0/dt0_1_db.py`。
- Schema迁移：`src/DT0/schema_migrations.py`及DT0初始化。
- 指标放行：`src/DT3/DT3_2_index_indicators.py`。
- 测试：`src/test/test_index_quote_batch_review.py`、Schema迁移及INDEX指标入口测试。

## 9. 修改前强制检查

实现前重新读取本说明、细分1.10、细分0.2、index_quote_audit.py、schema_migrations.py、dt0_2_init_db.py、DT3_2_index_indicators.py和所有关联测试。设计若变化，先更新主设计与本说明并获得确认，再修改Python。当前仅为设计，程序尚未创建。


## 2026-12-24 CI测试验收结果
GitHub Actions `indicator-v32-tests` run #167 SUCCESS。新增批次复核测试已纳入全量测试并通过；该结果不替代用户测试数据库的实际批次盘点。

## 10. CLI输出分层（2026-12-25）
默认输出必须摘要优先，避免历史批次逐条报告直接刷屏；不得因此减少内部验收检查或改变完整报告SHA。

### 10.1 默认摘要

- `--list`输出精简批次列表。
- `--batch-id <id>`先完整执行`build_batch_report`，再由纯展示函数生成摘要。
- 摘要字段至少包括batch元信息、counts、拟定批次状态、来源审计状态、逐行状态计数、跨批次副本检查汇总、count_issues、异常原因计数、write_allowed和完整报告的report_sha256。
- 摘要不得包含records、rejections、cross_batch_copy_checks等逐条大数组。
- 摘要的report_sha256必须是原始完整报告的report_sha256，不能对摘要另行计算。

### 10.2 完整报告

- 新增`--full-report`，仅用于`--batch-id <id>`只读模式。
- 完整报告输出字段、规范化规则和SHA计算方式完全保持现状。
- 支持shell重定向保存完整JSON；程序本身不创建固定路径、不自动覆盖文件。
- `--full-report`与`--list`、`--apply`互斥。

### 10.3 apply回执

apply仍在事务内重新生成完整报告并核对report_sha256；成功后只向stdout输出简短回执，包括batch_id、前后状态、来源审计结论、更新行数、review_id和report_sha256。完整report_json继续写入复核日志。

### 10.4 实现约束

- 新增纯函数构造摘要，不能修改传入的完整报告。
- 摘要统计必须从完整报告的records、rejections和cross_batch_copy_checks实时汇总，不得使用硬编码数量。
- 完整报告和摘要使用同一个report_sha256；报告内容及SHA版本不因展示模式变化。
- 参数组合非法时失败关闭。
- 不改变只读连接、正式库保护、单批次apply、事务回滚、日志追加和状态判定规则。

## 11. CLI输出分层实现记录（2026-12-25）

已在源码实现：
- 新增纯函数`build_batch_summary(report)`，从完整报告动态汇总逐行状态、异常原因、拒绝数量及跨批次副本统计。
- 默认`--batch-id`先生成完整报告，再输出摘要；摘要不包含逐条records、rejections和cross_batch_copy_checks数组。
- 新增`--full-report`，仅允许与只读`--batch-id`组合，显式输出原始完整报告。
- 摘要直接复用完整报告的report_sha256；不修改完整报告对象、报告版本或哈希计算口径。
- `--list`维持精简批次列表；apply仍只输出简短回执，完整报告继续写入复核日志。
- 非法参数组合失败关闭。

源码已提交GitHub main；本记录不代表测试已经运行通过，也不代表服务器已同步。
