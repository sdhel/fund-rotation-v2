# 程序设计说明：`src/test/test_csindex_weight_access_denial.py`

> 扫描基准：main `38d915a`；本说明对应一个且仅一个Python文件。  
> 本文是实现级说明；业务规则以`doc/`对应主设计为准。

### `src/test/test_csindex_weight_access_denial.py`
- 诊断官方权重文件访问受限时的响应状态和错误内容。
- 数量口径：请求尝试数、HTTP拒绝数、成功文件数；403后不得重试。
- 安全：不得绕过访问控制。


### `src/test/test_csindex_weight_access_denial.py`、`src/test/test_csindex_weight_file_endpoint.py`、`src/test/test_csindex_constituent_file_endpoint.py`、`src/test/test_csindex_constituent_history_paths.py`
- 均为外部端点诊断脚本，不属于纯离线单元测试；运行前需重新核对网络请求和访问控制边界。


## 修改前强制检查
1. 修改前先完整读取本说明。
2. 再读取本文件引用的`doc/`主设计、配置、Schema、调用方和关联测试。
3. 如设计变化，先更新主设计和本说明，之后才允许修改Python代码。
4. 修改后更新本说明中的接口、输入输出、状态、数量口径和测试结果。

## 数量核对
按本程序实际类型记录输入/请求数、原始返回数、解析数、有效数、拒绝/重复/冲突数、新增/更新数和最终输出数；只读程序应确认数据库前后数量不变；纯函数/包文件不适用的数量明确标记，不得虚构。不同单位不得直接相加。

## 实现状态说明
本说明基于当前源码扫描形成。字段级行为、SQL细节或外部接口契约在下一次修改前必须重新对照当前源码和测试核实；不得把尚未实现或未验收内容写成已完成。
