# 基金轮动 V2.0

Python ETF量化分析系统。当前已实现行情/净值/分红采集、数据审计、交易日历及指标计算；评分、交易信号、轮动决策和报告模块按设计文档逐步开发，未实现的流程不得视为已上线。

## 代码结构

```text
src/
├── main.py                 # 唯一系统主入口
├── DT0/                    # dt0_1数据库连接、dt0_2数据库初始化协调
├── DT1/                    # 行情、净值、分红及指数数据采集
├── DT2/                    # 交易日历、数据评审与质量检查
├── DT3/                    # 指标计算
└── test/                   # 自动化测试与只读诊断脚本
```

设计文档位于 `doc/`，按细分编号分类。DT1—DT8每个细分统一维护一份辅助模块总体设计说明（细分N.0）；没有实际辅助代码的细分明确标注未实现，DT8业务范围尚待定义。Python业务代码目录与已实现细分对应；具体实现以各细分文档及测试为准。项目长期架构、重要决策、变更记录和待办见 [PROJECT_MEMORY.md](PROJECT_MEMORY.md)。

## 环境

- Ubuntu 24.04
- Python 3.12+
- SQLite

## 安装

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 数据库初始化

```bash
python -m src.DT0.dt0_2_init_db
```

数据库路径可通过 `FUND_ROTATION_DB_PATH` 指定。测试环境必须显式使用测试数据库，禁止将测试命令指向生产数据库。

## 主流程

```bash
python -m src.main
```

主流程开关和历史数据起始日期由 `config/pipeline.json` 控制。

## 测试

```bash
python -m compileall -q src
python -m unittest discover -s src/test -p "test_*.py" -v
```

注意：`src/test/` 中同时包含unittest测试和需要单独运行的联网诊断脚本。上面的unittest发现命令只运行符合测试命名约定且包含测试用例的文件；联网诊断脚本应按其自身说明单独执行，不应批量触发。

## 安全约束

1. Source开发测试目录为 `/opt/fund_rotation_source`，生产目录为 `/opt/fund_rotation`。
2. 测试前确认 `FUND_ROTATION_DB_PATH` 指向Source测试库。
3. 初始化和结构升级必须幂等，不得清空或重建已有业务数据。
4. 未开发的评分、交易信号、轮动决策和报告流程不得打开对应执行开关。


## 指数历史行情采集

已新增腾讯指数历史日线采集程序，覆盖沪深300、中证红利、恒生科技、科创50和创业板指。配置位于`config/indices.json`，独立写入`index_master`与`daily_index_quotes`，不与ETF的`daily_quotes`混用。Source执行命令：

```bash
.venv/bin/python -m src.DT1.DT1_10_fetch_indices --start 20200101 --end YYYYMMDD
```

指数行情入库后仍需分别完成A股/港股交易日历审核，采集成功不代表指标输入已通过审核。
