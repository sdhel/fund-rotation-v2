# 同步
cd /opt/fund_rotation
git status -sb
git pull
source .venv/bin/activate

# 1 system
 sudo timedatectl set-timezone Asia/Shanghai

 sudo apt update
 sudo apt upgrade -y

 sudo apt install -y \
 python3 \
 python3-venv \
 python3-pip \
 git \
 unzip \
 curl \
 sqlite3 \
 build-essential

 # 2 git
 cd /opt/fund_rotation

 git --version

 git init -b main

 git remote add origin https://gitee.com/sdhel/fund-rotation-v2.git

 git remote -v

 d /opt/fund_rotation

 # 1. 创建项目目录
 mkdir -p src config data/raw data/backup reports logs tests

 # 2. 生成项目说明
 cat > README.md <<'EOF'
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
 EOF

 # 3. 生成依赖文件
 cat > requirements.txt <<'EOF'
 akshare
 pandas
 numpy
 pyarrow
 matplotlib
 EOF

 # 4. 生成ETF配置
 cat > config/etfs.json <<'EOF'
 {
   "fixed_income": [
     {"code":"510720","status":"planned_position_unconfirmed"},
     {"code":"159547","status":"watch"},
     {"code":"159201","status":"watch"}
   ],
   "technology": [
     {"code":"159742","status":"confirmed_holding","quantity":100000,"cost_per_unit":0.55},
     {"code":"515880","status":"watch"},
     {"code":"588170","status":"watch"},
     {"code":"159530","status":"watch"},
     {"code":"516630","status":"watch"},
     {"code":"516080","status":"watch"},
     {"code":"561910","status":"watch"}
   ]
 }
 EOF

 # 5. 生成双引擎评分权重
 cat > config/scoring_weights.json <<'EOF'
 {
   "fixed_income": {
     "dividend_sustainability": 0.25,
     "max_drawdown": 0.20,
     "profit_quality_cashflow": 0.15,
     "dividend_yield_valuation": 0.15,
     "ma20_ma60": 0.10,
     "macd": 0.05,
     "kdj": 0.03,
     "volatility": 0.07
   },
   "technology": {
     "macd": 0.20,
     "kdj": 0.10,
     "rsi": 0.10,
     "moving_averages": 0.15,
     "relative_strength": 0.15,
     "volume_turnover": 0.10,
     "capital_flow": 0.10,
     "drawdown_volatility": 0.10
   }
 }
 EOF

 # 6. 生成数据库连接程序
 cat > src/__init__.py <<'EOF'
 EOF

 cat > src/db.py <<'EOF'
 from pathlib import Path
 import sqlite3

 ROOT = Path(__file__).resolve().parents[1]
 DB_PATH = ROOT / "data" / "fund_rotation.db"

 def connect():
     DB_PATH.parent.mkdir(parents=True, exist_ok=True)
     conn = sqlite3.connect(DB_PATH)
     conn.execute("PRAGMA foreign_keys=ON")
     return conn
 EOF

 # 7. 生成数据库初始化程序
 cat > src/init_db.py <<'EOF'
 from .db import connect

 SCHEMA = """
 CREATE TABLE IF NOT EXISTS etf_master (
  code TEXT PRIMARY KEY,
  name TEXT,
  category TEXT,
  status TEXT,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
 );

 CREATE TABLE IF NOT EXISTS daily_quotes (
  code TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  open REAL,
  high REAL,
  low REAL,
  close REAL,
  volume REAL,
  amount REAL,
  PRIMARY KEY(code, trade_date)
 );

 CREATE TABLE IF NOT EXISTS fund_nav (
  code TEXT NOT NULL,
  nav_date TEXT NOT NULL,
  unit_nav REAL,
  accumulated_nav REAL,
  PRIMARY KEY(code, nav_date)
 );

 CREATE TABLE IF NOT EXISTS distributions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT NOT NULL,
  ex_date TEXT,
  record_date TEXT,
  cash_per_unit REAL,
  announcement_date TEXT,
  source TEXT
 );

 CREATE TABLE IF NOT EXISTS indicators (
  code TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  indicator_name TEXT NOT NULL,
  indicator_value REAL,
  PRIMARY KEY(code, trade_date, indicator_name)
 );

 CREATE TABLE IF NOT EXISTS scores (
  code TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  engine TEXT NOT NULL,
  score REAL,
  signal TEXT,
  details_json TEXT,
  PRIMARY KEY(code, trade_date, engine)
 );

 CREATE TABLE IF NOT EXISTS portfolio_positions (
  code TEXT PRIMARY KEY,
  quantity REAL,
  cost_per_unit REAL,
  status TEXT,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
 );
 """

 def main():
     with connect() as conn:
         conn.executescript(SCHEMA)
     print("Fund Rotation V2.0 database initialized.")

 if __name__ == "__main__":
     main()
 EOF

 # 8. 生成程序入口
 cat > src/__main__.py <<'EOF'
 def main():
     print("基金轮动 V2.0")
     print("基础项目骨架已部署。")

 if __name__ == "__main__":
     main()
 EOF

 # 9. 设置Git忽略规则
 cat > .gitignore <<'EOF'
 .venv/
 __pycache__/
 *.pyc
 .env
 *.db
 *.sqlite*
 data/raw/*
 data/backup/*
 logs/*
 reports/*
 !data/raw/.gitkeep
 !data/backup/.gitkeep
 !logs/.gitkeep
 !reports/.gitkeep
 EOF

 touch data/raw/.gitkeep data/backup/.gitkeep
 touch reports/.gitkeep logs/.gitkeep tests/.gitkeep

 # 10. 配置Git并提交
 git config user.name "Fund Rotation V2"
 git config user.email "fund-rotation-v2@localhost"

 git switch -C main

 git add -A
 git status

 git commit -m "Initialize Fund Rotation V2.0"

 # 11. 上传到Gitee
 git push -u origin main


 cd /opt/fund_rotation

 # 创建Python虚拟环境
 python3 -m venv .venv
 source .venv/bin/activate

\python\python313\python -m venv .venv
./.venv/bin/activate

 # 更新pip
 python -m pip install --upgrade pip

 # 安装项目依赖
 pip install -r requirements.txt

 # 初始化数据库
 python -m src.init_db

 # 检查数据库
 sqlite3 data/fund_rotation.db ".tables"

 # 启动程序
 python -m src

# 测试 akshare
(.venv) D:\codeBuddy\fund-rotation-v2>python -c "import akshare as ak; df=ak.fund_etf_hist_em(symbol='159742', period='daily', start_date='20260101', end_date='20261121', adjust=''); print(df.tail()); print('记录数量:',len(df)); print('字段:',df.columns.tolist())"
             日期     开盘     收盘     最高     最低      成交量           成交额    振幅   涨跌幅    涨跌额   换手率
208  2026-11-16  0.483  0.480  0.487  0.480  2203325  1.064353e+08  1.45 -0.62 -0.003  3.43
209  2026-11-17  0.473  0.475  0.479  0.468  2333375  1.106050e+08  2.29 -1.04 -0.005  3.63
210  2026-11-18  0.472  0.470  0.475  0.466  1928691  9.080205e+07  1.89 -1.05 -0.005  3.00
211  2026-11-19  0.466  0.459  0.466  0.458  2109904  9.730717e+07  1.70 -2.34 -0.011  3.28
212  2026-11-20  0.449  0.441  0.450  0.441  3003184  1.334436e+08  1.96 -3.92 -0.018  4.67
记录数量: 213
字段: ['日期', '开盘', '收盘', '最高', '最低', '成交量', '成交额', '振幅', '涨跌幅', '涨跌额', '换手率']   

python -c "from src.db import connect; c=connect(); sql='SELECT code,COUNT(*),MIN(trade_date),MAX(trade_date),SUM(CASE WHEN open IS NULL OR high IS NULL OR low IS NULL OR close IS NULL THEN 1 ELSE 0 END),SUM(CASE WHEN high<low OR high<open OR high<close OR low>open OR low>close THEN 1 ELSE 0 END) FROM daily_quotes GROUP BY code ORDER BY code'; print('代码 | 条数 | 最早日期 | 最新日期 | 空值数 | OHLC异常数'); [print(*r,sep=' | ') for r in c.execute(sql)]; c.close()"