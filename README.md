
# 基金轮动 V2.0



Python ETF双引擎量化分析系统。



## 模块

- V2.0-A：行情、净值、分红数据采集

- V2.0-B：指标计算、双引擎评分

- SQLite：结构化历史数据

- CSV/Parquet：原始数据归档



## 环境

Ubuntu 24.04 / Python 3.12+



## 初始化

python3 -m venv .venv

source .venv/bin/activate

pip install -r requirements.txt

python -m src.init_db



注意：当前版本是基础项目骨架，完整行情采集、

指标计算、评分和自动报告模块尚待开发。

