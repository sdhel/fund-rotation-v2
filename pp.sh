#!/bin/bash
set -e

# 基金轮动 V2.0 快速启动脚本

PROJECT_DIR="/opt/fund_rotation"
VENV_DIR="$PROJECT_DIR/.venv"

cd "$PROJECT_DIR"

if [ ! -f "$VENV_DIR/bin/activate" ]; then
    echo "[失败] Python 虚拟环境不存在：$VENV_DIR" >&2
    exit 1
fi

source "$VENV_DIR/bin/activate"

echo "======================================"
echo "基金轮动 V2.0"
echo "Python 虚拟环境已启动"
echo "项目目录：$PROJECT_DIR"
echo "Python：$(python -V 2>&1)"
echo "======================================"

# 让虚拟环境在当前交互 shell 中继续生效
exec "$SHELL"
