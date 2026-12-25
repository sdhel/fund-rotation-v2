# 程序设计说明：`src/test/test_index_quote_batch_review.py`

> 设计基准：main 2026-12-24；新建测试文件，尚未实现。业务规则以细分1.10第11—13节为准。

## 1. 测试范围

验证`src.DT1.DT1_0.index_quote_batch_review`的只读盘点、单批次报告、数量与来源证据核验、跨批次副本检查、显式状态写入、事务回滚和追加式复核日志。

所有测试使用`:memory:`或临时测试数据库；不得访问项目正式数据库，不联网，不调用腾讯/AKShare。

## 2. 只读行为

1. --list返回数据库全部指数批次摘要及准确的实际审计/拒绝行数。
2. --batch-id只读生成报告；运行前后批次、行情主表、来源审计、拒绝记录和复核日志行数/状态完全不变。
3. 只读模式不调用Schema初始化；缺表/缺列时明确失败且不创建数据库文件。
4. 报告规范JSON和SHA-256确定性：同一数据库快照重复生成的report_sha256相同。
5. 不存在的batch_id、无效参数和跨指数/日期范围错误均失败关闭。

## 3. 数量和元信息核验

6. persisted_record_count与实际批次审计行数一致时通过；不一致判INVALID。
7. rejected_record_count与实际拒绝凭证数一致时通过；不一致判INVALID。
8. raw_row_count小于审计行数加拒绝数判INVALID；大于时PENDING_REVIEW；完全相等才通过。
9. 请求日期非法、起止逆序、来源代码/指数主数据不匹配、审计行超出请求区间均阻断。
10. EMPTY/FAILED或没有审计行的批次不得判VALID。

## 4. 来源凭证与行情核验

11. 正确的规范化IndexQuoteRecord JSON及SHA-256通过；source_record_ref被篡改或JSON被改写后哈希不符判INVALID。
12. 外层index_code/trade_date与批次不符判INVALID。
13. 嵌套原始来源行JSON有效，原始日期和OHLC与规范化字段一致时通过；无法解析/缺关键字段为PENDING_REVIEW；明确值冲突判INVALID。
14. OHLC非正数、非有限值、缺失、high/low关系错误判INVALID。
15. ingestion_validation非PASS不得通过完整来源审核。
16. 非零拒绝凭证即PENDING_REVIEW；空拒绝原因、空凭证或计数矛盾判INVALID。

## 5. 主表与跨批次副本

17. 主表缺失、OHLC不一致、source_batch_id无对应审计副本、source_record_ref不一致判INVALID。
18. 同一指数日期的多个批次副本完全相同，报告保留并逐份列出，不因重复本身判错。
19. 同日副本原始JSON或哈希不同，所有涉及的待复核批次均不得VALID。
20. 主表指向另一个已存在且内容一致的批次时，次级重复批次复核不得错误改写主表source_batch_id或状态。
21. 某一重复批次尚未复核但凭证一致时，当前批次可完成自身复核；DT3仍因另一个批次未VALID而阻断指标。

## 6. 状态写入与安全

22. apply缺少--confirm、batch_id、report_sha256或显式FUND_ROTATION_DB_PATH时拒绝。
23. apply指向项目默认正式数据库路径时拒绝。
24. 报告SHA过期、批次状态变化、数据行变化或报告结论不可执行时，事务回滚且数据库完全不变。
25. 仅允许PENDING_CALENDAR/PENDING_REVIEW批次apply；VALID/INVALID批次拒绝。
26. apply只更新所选批次的批次/逐行状态；daily_index_quotes仅更新source_batch_id指向所选批次的主表行。
27. 同一事务写入index_quote_batch_reviews；复核报告JSON、SHA、前后状态和确认标记完整。
28. 模拟批次更新、主表更新或复核日志插入中途异常，所有状态和日志均回滚。
29. apply后原始source_row_json、source_record_ref、拒绝凭证、批次元信息和审计行数完全不变。
30. 一次apply只处理一个批次；不得提供全量批量放行路径。

## 7. 实现状态

上述是测试设计，不代表测试已编写或通过。实现前重新读取被测程序及对应Schema源码。

## 2026-12-24 测试源码实现状态

已建立`src/test/test_index_quote_batch_review.py`，覆盖只读报告确定性、批次列表实际计数、完整通过后原子写入、拒绝记录保持PENDING_REVIEW、raw数量差额、报告SHA过期失败和跨批次凭证冲突。另验证复核日志UPDATE/DELETE被触发器拒绝。测试尚未执行。


## 2026-12-24 CI测试结果
GitHub Actions run #167中本测试文件纳入全量198项剩余测试并通过。尚未在用户服务器测试数据库执行。

## 8. CLI摘要与完整报告输出测试（2026-12-25）
31. 默认单批次摘要不包含records、rejections、cross_batch_copy_checks等逐条大数组；摘要仍包含counts、状态汇总、异常原因计数、write_allowed和report_sha256。
32. 同一数据库快照下，默认摘要中的report_sha256与完整报告中的report_sha256完全一致。
33. 完整报告模式保留全部逐条records、拒绝凭证和跨批次副本明细，不因输出分层删减报告内容。
34. --full-report只允许与--batch-id组合；与--list或--apply组合必须失败关闭。
35. --list只输出精简批次列表，字段和实际审计/拒绝计数准确。
36. apply成功回执为精简结构；复核日志中保存的report_json仍为完整报告。
37. 摘要统计由报告数组动态计算；构造摘要不得修改原始报告对象或改变其report_sha256。
38. CLI摘要、完整报告、list和apply回执的stdout内容均为可解析JSON；错误信息输出stderr且返回非零退出码。

## 9. CLI输出分层测试实现记录（2026-12-25）

已新增测试：
- 摘要不包含逐条大数组，且保留数量、状态、拒绝信息和完整报告SHA。
- 构造摘要不修改原始完整报告。
- CLI默认输出摘要，`--full-report`输出完整逐条JSON；两者report_sha256一致。
- `--full-report`与`--list`组合返回参数错误。
- CLI输出通过JSON解析验证。

测试代码已提交GitHub main；尚未获得本次提交对应的CI运行结果。

## 10. 本次CLI输出调整CI结果（2026-12-25）

GitHub Actions `indicator-v32-tests` run #169，head commit `fb5070bd4608796e1abbb894677ec980f9e10b6a`，结论SUCCESS。Compile source、指标测试、交易日历测试、指数日历测试、行情审计测试、行情回补测试及剩余单元测试步骤均成功。
