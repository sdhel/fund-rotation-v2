# ETF历史行情分段补采程序实施说明

版本：V1.0  
适用范围：测试环境ETF历史行情补采  
代码入口：`python -m src.fetch_quotes`

## 1. 本次改动

- 历史行情按自然日分段请求，默认每段31天，避免单次请求区间过长。
- 支持指定单只ETF或数据库中全部ETF。
- 每个请求段独立保存采集批次、规范化行情行、SHA-256指纹和拒绝行。
- 请求异常保存FAILED批次；空结果保存EMPTY批次；部分解析成功保存PARTIAL批次。
- 识别常见限流错误，出现限流后停止后续请求。
- 新增`--resume`。只有当唯一VERIFIED统一日历覆盖整个请求段，且已存在SUCCESS批次、无拒绝行、采集行日期集合完整覆盖该段所有预期交易日时，才跳过该段。
- 对存在INVALID行情质量记录、数据不完整、日历未覆盖或批次失败的请求段，不会跳过。
- 断点检查只读，不修改行情和审计数据。
- 已修正日历核验逻辑：不能用交易日历VALID覆盖此前已发现的OHLCV INVALID质量结论。

## 2. 命令参数

```bash
python -m src.fetch_quotes --help
```

主要参数：

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--start` | 20260101 | 开始日期 |
| `--end` | 当前日期 | 结束日期 |
| `--code` | 全部ETF | 指定单只ETF代码 |
| `--chunk-days` | 31 | 每段自然日数量 |
| `--sleep` | 2.0 | 每次请求间隔秒数 |
| `--resume` | 关闭 | 启用安全断点续采 |

## 3. 测试环境建议命令

先拉取代码并完成单元测试：

```bash
cd /opt/fund_rotation_source
git pull origin main
python -m compileall -q src/fetch_quotes.py src/quote_backfill.py src/trading_calendar
python -m unittest discover -s tests -p "test_quote_backfill.py" -v
python -m unittest discover -s tests -p "test_trading_calendar.py" -v
python -m unittest discover -s tests -p "test_quote_audit.py" -v
```

确认测试通过后，再明确指定测试数据库执行补采：

```bash
export FUND_ROTATION_DB_PATH=/opt/fund_rotation_source/data/test_quote_audit.db
python -m src.fetch_quotes --start 20260101 --end 20261216 --chunk-days 31 --sleep 2 --resume
```

只采单只ETF时增加例如`--code 159742`。

## 4. 运行行为与安全边界

1. 本程序只应在`/opt/fund_rotation_source`和测试数据库执行；不得将环境变量指向`/opt/fund_rotation`生产数据库。
2. 采集会写入`daily_quotes`、`quote_ingestion_batches`、`quote_ingestion_records`及可能的`quote_ingestion_rejections`。
3. `daily_quotes`按`(code, trade_date)` UPSERT；审计批次及来源记录追加保存。重复运行可能产生新的审计批次。
4. 同一ETF同一日期的不同来源规范化内容若不一致，正式指标质量闸门会阻断，不应手工删除冲突记录来绕过。
5. `--resume`仅跳过完整成功批次，不代表数据已通过完整来源核验；未跳过的失败/部分/不完整段会重新请求。
6. 如果没有覆盖请求段的唯一VERIFIED日历，`--resume`会保守地重新请求，不会猜测交易日。
7. 采集成功不等于指标质量VALID。补采完成后，仍须逐日执行统一日历核验，再运行来源指纹、行情数值及重复记录一致性检查。
8. 当前指纹是AKShare返回DataFrame规范化行的SHA-256，不是腾讯原始HTTP响应的哈希或签名。

## 5. 验收边界

- 单元测试覆盖日期分段、完整段续采跳过、不完整段不跳过、无唯一已审核日历不跳过、INVALID记录不跳过。
- 交易日历测试新增用例，确保日历校验不会把OHLCV INVALID错误改成VALID。
- 单元测试通过不代表腾讯接口已经成功返回全年历史数据；必须以服务器实际采集批次和日期覆盖统计为准。
- 本次不执行生产数据库操作，也不直接触发正式指标批量计算。
