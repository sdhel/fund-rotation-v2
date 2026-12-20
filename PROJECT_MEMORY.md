# 基金轮动 V2.0 项目长记忆

> 用途：跨会话延续项目架构、设计决策、目录规范、已完成工作和未完成事项。  
> 最近整理：2026-12-16  
> 仓库：`sdhel/fund-rotation-v2`，主分支：`main`

## 1. 项目协作与变更原则

1. 项目设计文档是规则总纲；细分文档负责定义各模块的具体职责、口径和规则。代码、配置、数据库Schema、测试和文档必须相互对应。
2. 未经用户确认的参数或规则不得写成正式规则；拆分/归档文档时优先保留已确认内容，不擅自补齐空白规则。
3. 用户偏好直接在 GitHub 仓库提交 Python、配置和文档修改，再由 Ubuntu Source 环境拉取验证；不要要求用户每次下载后手动上传。
4. 每次 GitHub 写入前重新读取 main HEAD；创建提交时使用当前 HEAD 作为 parent，更新分支时使用 expected SHA 防止覆盖并发修改。
5. 开发和测试只在 `/opt/fund_rotation_source` 进行；生产目录 `/opt/fund_rotation` 不得随意更新。Source 验证通过并经明确安排后，才考虑生产同步。
6. 测试命令必须显式确认 `FUND_ROTATION_DB_PATH` 指向测试数据库。不得在生产库上试验初始化、采集或结构变更。
7. 不得把 GitHub 提交成功等同于服务器已拉取、程序已运行或测试已通过；状态必须分别记录。
8. AI生成的报告、分析结果和临时输出放在仓库 `OutPut/`；设计文档放在 `doc/`，不要混放。

## 2. 总体业务细分与文档目录

设计文档统一放在 `doc/`，按业务流程细分：

| 细分 | 目录 | 职责 |
|---|---|---|
| 细分0 | `细分0_数据库初始化/` | 数据库路径、连接、基础结构、初始化协调、结构版本与迁移 |
| 细分1 | `细分1_收集数据/` | 行情、净值、分红、指数成分及其他数据源采集 |
| 细分2 | `细分2_评审数据/` | 交易日历、完整性、准确性、异常检测与质量审核 |
| 细分3 | `细分3_计算指标/` | 指标公式、技术指标、分红统计、复权及指标计算 |
| 细分4 | `细分4_综合评分/` | 指标权重、评分模型、分类评分与综合评分 |
| 细分5 | `细分5_交易信号/` | 买入、卖出、持有信号及风险控制 |
| 细分6 | `细分6_轮动决策/` | ETF比较、资产配置、预算、仓位与组合调整 |
| 细分7 | `细分7_报告输出/` | 报告结构、生成规则与输出规范 |

文档命名统一为 `细分N.M 文件名称.md`：
- N为业务细分编号；M为该细分内从1开始的顺序号。
- 文档移动到其他细分时，必须同步调整文件名前缀、文档标题、文档编号和交叉引用。
- 已分配编号不重复使用；新增文件使用该细分下一个可用编号。
- 暂未开展的细分目录也预先建立，使用 `.gitkeep` 保留空目录。
- `OutPut/` 只存程序运行报告、分析结果、临时输出和导出数据。

## 3. Python 源码目录规范

`src/` 主目录只保留唯一入口 `main.py`，业务代码按 DT 编号分组：

```text
src/
├── main.py
├── DT0/       # 数据库基础层、初始化协调
├── DT1/       # 数据采集
├── DT2/       # 数据评审
├── DT3/       # 指标计算
└── test/      # 测试及独立诊断脚本
```

- DT0—DT3与细分0—细分3对应；后续评分、信号、轮动决策、报告模块按设计逐步建设，不得把尚未实现的DT4—DT7写成已上线。
- 只有有明确细分文档编号的模块文件才使用编号前缀，例如 `DT1_1_fetch_quotes.py`、`DT1_3_quote_audit.py`、`DT2_2_trading_calendar/`、`DT3_1_indicators/`。辅助模块可保留描述性文件名。
- `src/test/` 集中保存测试。这里既有 unittest 测试，也有需单独执行的联网诊断脚本；不要假设 unittest discover 会执行纯诊断脚本的 main。
- 迁移后统一使用新导入路径和模块启动方式，例如：
  - `python -m src.main`
  - `python -m src.DT0.dt0_2_init_db`
  - `python -m src.DT1.fetch_nav_history`
  - `python -m src.DT2.validate_nav`
  - `python -m src.DT1.DT1_1_fetch_quotes`
- `run_nav_pipeline.sh` 已按新路径更新。
- `src/__init__.py`、`src/__main__.py` 已移除，按 namespace package 方式组织；入口是 `src.main`。

## 4. DT0 数据库职责边界

DT0 是 DT1—DT7 共用的数据库基础层，负责数据库路径解析、连接管理、基础连接配置和初始化协调。业务模块仍应拥有其业务表结构定义及相应初始化函数，由DT0统一协调调用；不要把业务表DDL和业务规则无限集中到DT0。

数据库路径优先使用环境变量 `FUND_ROTATION_DB_PATH`；未设置时才使用项目默认路径。初始化必须幂等，不能清空、删除或重建已有业务数据。当前代码历史上可能仍存在集中式DDL，模块自主管理表结构尚需检查，不能仅凭目录迁移认定已完全实现。

## 5. 2026-12-16 已完成的目录与文档整理

### 5.1 源码重组

已提交源码目录重组：
- `src/` 主目录收敛为 `main.py`。
- 数据库代码归入 `src/DT0/`。
- 行情、净值、分红、指数采集及采集辅助模块归入 `src/DT1/`。
- 交易日历、净值/分红校验归入 `src/DT2/`。
- 指标计算模块归入 `src/DT3/`。
- 原测试目录内容迁入 `src/test/`。
- README、VS Code启动配置、GitHub Actions工作流、行情补采实施文档等已同步调整新路径。
- GitHub Actions工作流改为编译 `src`，并从 `src/test` 发现和执行相关测试。

重组后的关键模块示例：
- `src/DT0/dt0_1_db.py`、`src/DT0/dt0_2_init_db.py`
- `src/DT1/DT1_1_fetch_quotes.py`、`src/DT1/DT1_3_quote_audit.py`
- `src/DT1/fetch_nav_history.py`、`src/DT1/fetch_dividends.py`、`src/DT1/fetch_index_weights.py`
- `src/DT2/DT2_2_trading_calendar/`、`src/DT2/validate_nav.py`、`src/DT2/validate_dividends.py`
- `src/DT3/DT3_1_indicators/`、`src/DT3/calculate_indicators.py`

### 5.2 文档归档与细分0设计

- `Doc/程序开发规范.md` 已移动到 `doc/程序开发规范.md`。
- `Doc/install.md` 已移动到 `doc/install.md`。
- `Doc/设计说明.md` 已移动到 `doc/设计说明.md`；根目录原有独立的 `设计说明.md` 保留，不要误删或混淆。
- 原单份细分0.1设计已拆分为两份并与程序一一对应：
  - `doc/细分0_数据库初始化/细分0.1 数据库路径与连接设计.md` ↔ `src/DT0/dt0_1_db.py`。
  - `doc/细分0_数据库初始化/细分0.2 数据库结构初始化设计.md` ↔ `src/DT0/dt0_2_init_db.py`。
- `doc/README.md` 已补充细分0，并说明DT0与业务模块的表结构职责边界。
- 历史 `Doc/` 下其他旧文档仍可能存在，未全面迁移/删除前不要假设整个旧目录已清空。

### 5.3 指数成分股涨跌家数及权重采集

- `doc/细分1_收集数据/细分1.2 指数成分股涨跌家数设计.md` 已记录设计及实施状态。
- 中证红利指数代码为 `000922`。官方样本权重采集采用单次请求、审计记录和明确失败停止策略；不得枚举历史日期、绕过访问控制或在403后反复重试。
- 2026-12-16 Ubuntu Source测试环境执行一次官方权重采集，审计批次 `bc7cc4b7-465c-48c8-bf87-2a745f44b318`，状态 `BLOCKED`；官方文件服务器拒绝访问，权重日期未取得、逐股权重记录数为0，本轮停止且未重试。
- 已对官网详情接口及其返回的单个文件URL做只读403响应诊断；详情接口可返回HTTP 200，但文件访问被拒绝。不得将该次结果描述为已成功取得权重。
- 该次设计记录要求后续只读SQL核对审计表是否保存该批次、权重明细表是否为空；再完善官方浏览器下载文件的离线导入验收入口。离线导入验收完成前，不开展加权广度计算，也不把采集权重用于正式评分或交易信号。
- 权重日期、成分权重快照和计算口径必须有可追溯来源；不得使用未经核验的旧权重代替当日权重。
- 曾对官网详情响应结构增加严格校验：必须是dict，`data`必须是dict，`样本权重`必须是非空list；无效结构应明确失败。

### 5.4 交易信号文档归类

原三份文档从旧 `Doc/` 目录移动到细分5，并重新编号：
1. `doc/细分5_交易信号/细分5.1 红利买卖点确认.md`
   - 文档编号：`FR-V2-D5.1-FIXED-INCOME-SIGNAL`
2. `doc/细分5_交易信号/细分5.2 恒生科技买卖点确认.md`
   - 文档编号：`FR-V2-D5.2-HSTECH-SIGNAL`
3. `doc/细分5_交易信号/细分5.3 科技买卖点确认.md`
   - 文档编号：`FR-V2-D5.3-TECH-SIGNAL`

归类边界：
- 指标公式由细分3负责。
- 综合评分由细分4负责。
- 仓位/资金预算由细分6负责。
- 交易信号由细分5负责。
- 159742恒生科技ETF单列细分5.2；其他科技ETF列细分5.3。
- 拆分时保留已有规则，不擅自添加买卖触发公式或指标阈值。

### 5.5 仓位计算文档归类

原文件 `Doc/细分4-仓位计算.md` 已移动并重新编号为：

`doc/细分6_轮动决策/细分6.1 仓位计算.md`

- 文档编号：`FR-V2-D6.1-POSITION`
- 标题：基金轮动 V2.0 细分6.1：仓位计算
- 归入细分6的原因：内容涉及组合总资产、可投资资金、类别预算、单只ETF目标配置、动态权重、现金储备、风险约束、分红利息记账及虚拟持仓衔接，属于组合层仓位分配和轮动决策。
- 细分4提供评分依据，细分5提供交易信号，细分6将评分、信号和风险约束转化为目标仓位与资金预算。
- 文档中的交叉引用已调整：交易信号引用细分5.x，指标公式引用细分3.x，评分引用细分4.x。
- 仅调整归档、编号和引用，没有擅自修改原仓位规则或未确认参数。

## 6. 2026-12-16 GitHub提交记录

仓库：`sdhel/fund-rotation-v2`，分支：`main`。

本日主要提交（按本轮可核验记录）：
- `0f3d4ba5b30833667fc43e7d357eb0747f042e5c` — `refactor: organize source modules under DT0-DT3`
- `7686706e3375f8b798d26fe8712c4116d8fba6aa` — `docs: add DT0 database initialization design`
- `39c6f7b4fcbf35b4212d5e2726a569115c7d985c` — `docs: record blocked first live CSI 000922 weight collection test`
- `42d70d3bfc2774e468395c4698d3e59c614cf134` — `fix: validate official index detail response structure`
- `7e93c5ff0e592de93001a0dd90122578c914dc96` — `docs: move development standards into doc`
- `ef9f17fdae3e72333aa0ce872935cef353175560` — `docs: move install guide into doc`
- `47ccf3dd1862c145b89df34a3d9c8c0691e8691c` — `docs: move design overview into doc`
- `4b07de279c0fa96a1772bacc99f846361a89b871` — `docs: organize trading signals and create remaining sections`
- `a758bade26cbf9b10c41a6a57658f95ef86e7597` — `docs: move position calculation into rotation decisions`

本记忆文件写入前核对到的最新 main HEAD 为：
`a758bade26cbf9b10c41a6a57658f95ef86e7597`。

## 7. Source服务器与验证状态

Source目录：`/opt/fund_rotation_source`  
生产目录：`/opt/fund_rotation`  
Source测试数据库常用路径：`/opt/fund_rotation_source/data/test_fund_rotation.db`

同步命令：
```bash
cd /opt/fund_rotation_source
git pull --ff-only
```

重要状态：
- 本日上述源码和文档变更已提交GitHub main。
- 截至本记忆整理时，没有证据证明最新提交 `a758bade` 已被Source服务器拉取。
- 不能声称本次目录重组后的完整 compileall/unittest 已在服务器全部通过；需要用户回传服务器执行结果或通过可用服务器工具实际核验。
- 生产目录 `/opt/fund_rotation` 未授权更新，保持不动。
- Source同步后建议先检查Git HEAD、目录树、导入路径，再执行编译和相关离线测试；联网诊断脚本应按单项说明单独运行，不要批量触发。
- 对数据库初始化或采集命令，必须再次确认测试库环境变量，不能默认路径安全。

## 8. 后续工作清单

1. Source服务器拉取最新main，确认HEAD为本记忆文件提交对应版本；核对 `src/` 和 `doc/` 目录。
2. 在Source环境运行 `python -m compileall -q src`，再按测试范围执行 `python -m unittest discover -s src/test -p "test_*.py" -v`；核实联网诊断脚本没有被误执行。
3. 复核 `src/DT0/dt0_1_db.py` 的项目根目录定位是否采用新目录层级（通常需基于 `Path(__file__).resolve().parents[2]`），以及 `init_db.py` 的导入路径。
4. 复核业务表DDL是否仍集中在DT0；若仍集中，后续按细分0.1设计逐步让业务模块定义自己的表结构初始化函数，由DT0协调，不进行未经确认的大规模Schema重构。
5. 对中证红利权重采集审计批次 `bc7cc4b7-465c-48c8-bf87-2a745f44b318` 做只读SQL核验；继续遵守官方访问拒绝即停止、不重试、不绕过的约束。
6. 完善官网浏览器下载文件的离线导入验收流程；在其通过前，不将指数权重用于加权广度、评分或交易信号。
7. 继续按细分0—7整理文档；每次移动文件都更新标题、编号、目录、README引用和交叉引用，并检查是否有遗留旧路径。
8. 评分（DT4）、交易信号（DT5）、轮动决策（DT6）、报告输出（DT7）按文档逐步实现；设计文档未确认或代码未验收的能力不能标记为已上线。

## 9. 重要业务约束提醒

- 基金轮动组合采用虚拟参考组合，不连接真实证券账户、不自动向券商下单。
- 正式收盘数据用于组合配置和虚拟交易；原始收盘价用于成交、持仓市值和组合估值，前复权序列仅用于技术指标。
- 分红独立记账，按实际到账日进入虚拟现金，不增加基金份额；不能用复权处理重复计算分红收益。
- 目标配置变化本身不触发交易；买卖必须有当日有效信号并满足预算、风险、现金和单只ETF上限约束。
- 组合风险、现金储备和类别预算优先级高于动态权重；不融资、不透支、不挪用其他类别预算。
- 历史回测必须使用当时可得数据、当日有效基金池和当时生效的参数版本，不得使用未来数据或当前基金池回填历史。

---
维护规则：每次重要架构、目录、业务规则、服务器部署状态发生变化时，更新本文件的“已完成工作”“提交记录”“验证状态”和“后续工作”，保留历史决策，不用当前状态覆盖仍有审计价值的历史结果。


## 2026-12-16 指标安全闸门修复
- GitHub main 新提交：`7e23b3b72e3490fb97a8014ca9d7ab980385ef99`（fix: fail closed on unverified indicator inputs）。
- `src/DT0/dt0_2_init_db.py` 已纳入 `initialize_v32_schema(conn)`，由DT0协调初始化V3.2审计表。
- `verified_runner.py` 仅将交易日历状态为 `VALID` 的日期视为交易日；INVALID/PENDING均不放行。
- `src/main.py` 的技术指标阶段已暂时禁止调用旧版 `calculate_indicators.py`，在复权与V3.2审计保存链路完成前明确失败关闭。
- 当前提交未实现分红/份额变动事件数据库读取及复权调用，也未接通V3.2正式结果保存；Source服务器测试和生产部署均未完成。


## 2026-12-16 指数技术指标统一架构推进
- GitHub main基线：`d62c769c28ba12a0bd48aeed3061e5a7ba81bf2e`。
- 已复核V3.2代码：`IndicatorRun`和`indicator_runs`支持`ETF/INDEX`；`quality.py`的OHLC质量校验可按INDEX不要求volume/amount；但`verified_runner.py`当前正式数据库入口仍只读取`daily_quotes`并拒绝INDEX。
- `runner.py`当前批量纯计算器仍是ETF专用，要求`cash-dividend-adjusted`输入并计算AverageAmount；不能直接把它用于指数。
- 细分1.2已存在指数成分股广度设计，定义五个指数及其成分股涨跌家数口径；该模块与指数自身OHLC技术指标是两条独立数据链。
- 在细分3.1新增第13节“INDEX指数技术指标扩展设计（待实施）”：指数使用独立行情表、来源审计和市场交易日历；价格技术指标可复用纯公式；不应用ETF分红/份额复权、分红收益率或AverageAmount；INDEX参数独立评审；正式入口必须通过数据库审计并调用追加式保存。
- 本次仅更新设计文档和项目记忆，不修改Python、配置或数据库Schema；未创建指数行情表，未实现INDEX正式计算入口。
- Source服务器尚未拉取本次文档更新；生产目录保持不动。


## 指数指标纯计算执行器第一阶段（2026-12-16）
- GitHub main基线：`e2711d04d015ef5b84fcc0f2829a5c5fee1bfa63`；本次在其后增加INDEX纯计算执行器。
- `core.py`：OHLC检查显式区分ETF/INDEX；ETF默认仍要求正成交量和成交额，INDEX可缺省成交量和成交额。KDJ、ATR、波动率增加可选标的类型，默认ETF以保持既有调用行为。
- `runner.py`：新增`IndexTechnicalConfig`、`IndexTechnicalInput`和`_calculate_index_technical_batch_unchecked`，仅处理价格类Return_N、MA、MACD、波动率、MDD；不计算AverageAmount、分红指标或ETF复权。
- 新增`src/test/test_indicators_index_runner.py`，覆盖INDEX缺少成交量/成交额、ETF默认规则保持、标的类型与价格口径校验。
- 这是内部纯计算执行器，不具备数据库来源审计和官方日历闸门，不得用于正式评分或交易信号；Source服务器尚未拉取和运行测试。


## GitHub Actions依赖缺失问题（2026-12-16）
- `005112d6c8246beea8cc33749a1ac8c251286589`的GitHub Actions运行中，编译、指标专用测试、交易日历、行情审计和行情补采步骤通过。
- 最后的全量测试步骤运行86项测试时有18个模块导入错误，日志证实原因为工作流未安装项目依赖，缺少`akshare`和`pandas`，不是已执行指标专用测试的失败。
- 已修改`.github/workflows/indicator-v32-tests.yml`，新增安装`requirements.txt`步骤；新提交的CI结果待确认。


## 2026-12-17 DT0文档与程序编号一一对应
- 用户明确要求同一份细分设计不能覆盖多个程序；细分0拆分为细分0.1和细分0.2。
- 细分0.1《数据库路径与连接设计》唯一对应 `src/DT0/dt0_1_db.py`。
- 细分0.2《数据库结构初始化设计》唯一对应 `src/DT0/dt0_2_init_db.py`。
- 所有业务模块和主入口的DT0导入路径统一调整为新文件名；初始化命令统一为 `python -m src.DT0.dt0_2_init_db`。
- 本次仅调整文件拆分、编号、导入引用及文档目录；数据库逻辑保持不变。Source验证尚待执行，生产目录保持不动。

## 2026-12-17 DT1_0辅助模块设计说明规则
- 用户明确：DT1_0辅助模块只需要一份总体设计说明，不按每个辅助Python文件分别建立设计文档。
- 统一文档：`doc/细分1_收集数据/细分1.0 DT1数据采集辅助模块设计说明.md`。
- 该文档集中描述DT1采集流程共用的辅助模块；正式采集程序DT1_1—DT1_9仍按各自正式程序说明管理。
- 当前已核对的辅助代码包括：`src/DT1/acquisition.py`（日期/请求间隔校验及限流识别）、`src/DT1/quote_backfill.py`（行情分段与安全断点跳过判断）、`src/DT1/index_weights.py`（中证红利000922官方权重文件解析、审计和保存）。
- `src/DT1/DT1_3_quote_audit.py`是独立的行情来源审计实现，归属正式审计程序，不重复列入DT1_0辅助模块。
- 本次设计文档只记录当前代码事实；辅助模块物理目录迁移及文件重命名仍需后续整体重构时同步处理导入和测试，不代表本次已移动源码。



## 2026-12-17 DT1—DT8辅助设计说明统一规则与核对

- 用户要求DT1至DT8各细分更新辅助模块设计说明；每个细分只使用一份总体辅助设计说明，不按Python文件拆分。
- 统一规则：DTN辅助说明编号为细分N.0；正式业务程序仍按各自细分编号独立设计。文档只描述当前真实存在的辅助代码；没有代码时明确记录尚未实现。
- DT1：统一文档为`doc/细分1_收集数据/细分1.0 DT1数据采集辅助模块设计说明.md`。当前辅助代码为`acquisition.py`、`quote_backfill.py`、`index_weights.py`；`DT1_3_quote_audit.py`是独立正式行情来源审计程序，不归入DT1_0。
- DT2：新增`doc/细分2_评审数据/细分2.0 DT2数据评审辅助模块设计说明.md`，记录`DT2_2_trading_calendar/calendar.py`的版本化官方日历、来源校验、日期核验及审计状态联动辅助逻辑。CLI为正式入口；净值、分红质量检查是独立只读程序。当前CLI仅开放SSE，不能将核心代码的域名校验能力描述为已启用SZSE流程。
- DT3：新增`doc/细分3_计算指标/细分3.0 DT3指标计算辅助模块设计说明.md`，统一记录指标纯计算核心、交易日适配、质量检查、配置、审计存储、公司行为因子存储、分红辅助、内部runner及数据库闸门。辅助包当前物理路径仍为`src/DT3/DT3_1_indicators/`。
- DT4、DT5、DT6、DT7：分别新增细分4.0至细分7.0辅助设计说明。核对时仓库不存在`src/DT4/`至`src/DT7/`，文档只记录当前无辅助代码，不声称评分、信号、轮动决策或报告程序已经实现。
- DT8：新增`doc/细分8_待定义/细分8.0 DT8辅助模块设计说明.md`。DT8业务职责未在当前总体设计和源码中确认；不得擅自定义业务名称、规则、表或代码。
- 本次文档更新不移动或重命名源码，不修改业务逻辑和数据库Schema。GitHub提交成功、Source拉取、Source测试及生产部署必须分别记录。


## 2026-12-17 指数历史行情采集首版

- 指数范围确认：沪深300(000300)、中证红利(000922)、恒生科技(HSTECH)、科创50(000688)、创业板指(399006)，独立于10只ETF行情。
- 数据源固定腾讯AKShare `index_zh_daily_tx`，不使用东方财富。腾讯代码：sh000300、sh000922、hkHSTECH、sh000688、sz399006。
- 只读接口探测已验证5/5可用。A股四个指数各1686行，最早2020-01-02；恒生科技1575行，最早2020-07-27；探测最晚日期均为2026-12-16。返回字段date/open/close/high/low/volume/turnover/amount。
- 历史请求起始日统一2020-01-01；恒生科技按接口实际最早日期入库，不填补更早日期。
- 新增`config/indices.json`、`src/DT1/DT1_10_fetch_indices.py`和辅助模块`src/DT1/DT1_0/index_quote_audit.py`。
- 指数主表为`index_master`，日线为`daily_index_quotes`；独立审计表为`index_quote_ingestion_batches`、`index_quote_ingestion_records`、`index_quote_ingestion_rejections`。不写ETF的`daily_quotes`。
- 指数只保存OHLC，成交量/换手率/成交额不作为必需指标字段。新行情保持`PENDING_CALENDAR`，待A股与港股各自交易日历审查；腾讯数据不应误称为交易所官方原始文件。
- 首版程序及离线测试已加入GitHub；Source端真实采集、全量测试和数据库数据核对尚待执行。生产目录`/opt/fund_rotation`保持不动。


## 2026-12-20 ETF与INDEX技术指标共用计算层重构

- GitHub main基线：`9d4516e95ad99ae19836ba781d0bfc6140ee4395`。
- `runner.py`将ETF与INDEX共有的逐日价格批量计算编排抽取为`_calculate_shared_price_batch()`，共用Return_N、MA、MACD、波动率和最大回撤；ETF通过可选参数额外计算AverageAmount，INDEX不传入成交额。
- ETF/INDEX各自入口仍保留独立标的类型、价格口径及OHLC质量闸门；ETF成交量/成交额要求未放宽，INDEX仍允许volume/amount为空。
- `specialized.py`的KDJ、RSI、MACD、BOLL、ATR、波动率交易日适配器新增可选`instrument_type`，默认ETF以保持既有调用兼容；指数必须显式传入INDEX。平均成交额及公司行为处理仍是ETF专属。
- 新增INDEX适配器缺少成交量/成交额测试，以及ETF/INDEX在相同OHLC价格序列下共用批量指标值一致性测试。
- 文档同步更新：`doc/细分3_计算指标/细分3.0 DT3指标计算辅助模块设计说明.md`、`细分3.1 指标计算模块V3.2实现说明.md`。
- 本次不改正式V3.2参数，不擅自将KDJ/RSI/BIAS/BOLL/ATR加入正式评分或INDEX批量结果。INDEX正式数据库入口、独立行情来源审计、市场日历闸门和原子保存仍待实现。
- 本次代码尚未在Source服务器执行compileall和全量unittest；GitHub提交不等于Source验证通过。生产目录`/opt/fund_rotation`保持不动。


## 2026-12-20 INDEX正式数据库计算入口首版

### GitHub main变更
本轮基于已通过Source端100项测试的基线`54fffc592a4bd6da46df11e01f5800f34f738f9d`继续开发。相关提交：
- `26ac250d7c9f6b0222e454bbb02cc90fd83f0bd8` — `feat: persist explicit index calendar code`
- `47df716c83a85e097724bb669125804d0cec3a8f` — `fix: validate index dates by explicit calendar code`
- `e6119a9a9878f0857070f9c89266db844cb423ea` — `feat: add audited index indicator database entry`
- `71c9d88f69ce2587c48cc97d0bb05c752b2b4a9c` — `fix: enforce index calendar code in indicator entry`
- `89244dda5edfcdc892aa63a5e2fc17d5863a2677` — `test: cover audited index indicator database entry`
- `03a469bd404a7d9e8c7abf75d7bc4dde7e00137f` — `docs: specify index indicator database entry`
- `a8e5e488533f7e5a3e1c5a128ba676c8b1fc009f` — `docs: update index database entry implementation status`
- `0bd6e299b0c568a6b09c7057ea529cd9de4c99dd` — `docs: record index database runner boundary in DT3 helpers`
- `6827b65dea34183c318cd0afa34cb3d61f28efc6` — `docs: index DT3.2 program and design`

### 已实现内容
- 新增正式程序`src/DT3/DT3_2_index_indicators.py`，唯一对应`doc/细分3_计算指标/细分3.2 INDEX指数指标数据库计算设计说明.md`。
- 正式入口：`calculate_and_save_index_technical_batch_from_db(conn, run, config)`。只接受INDEX运行对象和显式`IndexTechnicalConfig`；行情、来源引用、质量标志及交易日状态全部从数据库读取。
- 从`index_master`读取来源、来源代码、启停状态和`calendar_code`；从`daily_index_quotes`读取OHLC；从独立指数批次与逐日审计表核验所有审计副本、SHA-256、来源代码、批次状态、日历版本及主表数值一致性。
- 对来源审计副本冲突、哈希不匹配、主表数据不一致、日历待核验/撤销、最新日期未通过核验等情况失败关闭。
- 已验证交易日缺失行情时保留显式无效缺口；日历覆盖未知日期也保留无效缺口，阻止指标跨越未知日期计算。
- `index_master`新增`calendar_code`并提供增量迁移：CN→SSE，HK→HKEX；`validate_quote_calendar()`按显式字段校验，市场与日历代码不匹配时不回退到其他日历。
- 首版仅计算并保存Return_N、MA、MACD、年化波动率和最大回撤，价格口径固定为`official-index-price`。不计算AverageAmount、分红指标或ETF复权，不擅自加入KDJ/RSI/BIAS/BOLL/ATR。
- 结果通过`save_indicator_batch()`追加保存运行批次及结果行，使用其事务保证单批次原子保存。
- 新增测试`src/test/test_index_verified_runner.py`，覆盖有效保存、待核验日历、主表值不一致、重复审计冲突、日历撤销、calendar_code错配和ETF运行对象拒绝。
- 更新细分3.0、3.1、3.2设计文档及`doc/README.md`，明确文档与正式程序一一对应。

### 验证状态
- 在前一基线`54fffc5`上，Source服务器已回传编译通过、指标专项9项通过、全量100项测试通过。
- 上述INDEX数据库入口及其后续文档提交均发生在该Source测试之后；**本轮新增代码尚未在Source服务器执行compileall和全量测试，也尚未取得GitHub Actions本轮结果**。
- 本轮未初始化、迁移或计算生产数据库；`/opt/fund_rotation`保持不动。
- 当前不接入DT4评分、DT5交易信号或DT6轮动决策；不改变正式ETF复权安全闸门。

### Source下一步验证
在`/opt/fund_rotation_source`执行：
```bash
cd /opt/fund_rotation_source
git pull --ff-only
git log -1 --oneline
.venv/bin/python -m compileall -q src
.venv/bin/python -m unittest \
  src.test.test_index_verified_runner \
  src.test.test_index_calendar \
  src.test.test_index_quote_audit \
  src.test.test_indicators_index_runner \
  src.test.test_indicators_runner -v
.venv/bin/python -m unittest discover -s src/test -p "test_*.py" -v
```
需回传完整输出。通过后，再对Source测试库进行只读Schema和数据状态核对；不得对生产目录执行初始化、迁移或计算。


## 2026-12-20 INDEX价格口径命名修正与CI验证补充

- 复核DT1.10设计说明后确认：指数历史OHLC实际来自腾讯接口，经AKShare `index_zh_daily_tx`获取，不能把数据来源描述为交易所官方原始文件。
- 因此将INDEX指标输入价格口径从`official-index-price`修正为`unadjusted-index-price`。该名称只表示指数原始价格未进行ETF分红/份额复权，不对行情来源权威性作额外承诺。来源权威性由`source_id`、`source_symbol`、逐行哈希和审计链记录。
- 同步修改`runner.py`、DT3.2正式入口、INDEX纯计算测试、数据库入口测试，以及细分1.10、细分2.1、细分3.0、细分3.1、细分3.2设计文档。
- 增加旧版`index_master`的`calendar_code`增量迁移测试，确认CN→SSE、HK→HKEX。
- 新增/修正相关提交：
  - `380a4e6397b8b00de7f562310f1cb8552330dc009` — `fix: distinguish raw index price basis from source authority`
  - `be6c0f2d576e7ed24e57be3c3d259adb3ccf5f36` — `fix: use unadjusted index price basis`（测试）
  - `7b446aee43aa9d4d90bddc02d39b763723e73161` — `fix: use unadjusted index price basis`（数据库入口）
  - `0d7ac2f6722f748cec4c7efdc80b34ad8e3fd94b` — `test: assert unadjusted index price basis`
  - `ea9e4d9c0926c9d087d175646d7d8312b906efdb` — `test: cover index calendar code schema migration`
  - `c3b60f9ed40fcb97c7f4cd7f126f2ab96f0ad25e` — `docs: record index calendar code field in DT1`
  - `0ff6c9f20eb1a013b6e7e150c8ffb41a27439898` — `docs: align index raw price basis terminology`
  - `4c8cfa6ffb00ebc299a086f1a50bf141ba299345` — `docs: clarify Tencent index raw price basis`
- GitHub Actions工作流`indicator-v32-tests` Run #122（Run ID `50626915104`）已完成成功：依赖安装、compileall、指标专项、交易日历、指数日历、行情审计、行情补采和全量测试步骤全部成功。该运行对应`0d7ac2f`，包含INDEX数据库入口和价格口径修正。
- Run #123（Run ID `50626959938`）已完成成功；依赖安装、编译、专项测试、日历/审计/补采测试和全量测试全部通过，全量`Ran 108 tests`。日志确认旧index_master的calendar_code迁移测试及7项INDEX数据库入口测试均通过。
- Source服务器尚未拉取本轮新提交；前一轮Source的100项通过结果只适用于`54fffc5`基线，不能代替本轮Source验证。生产目录`/opt/fund_rotation`保持不动。


- 最新补充：细分3.2设计说明和细分3.1实现说明已记录GitHub Actions Run #123全量108项通过；Source端仍待拉取和执行。