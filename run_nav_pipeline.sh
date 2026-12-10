#!/usr/bin/env bash
# 基金轮动 V2.0 - 历史净值采集与质量检查流水线
# 仅允许操作 Source 项目的测试数据库，不触碰生产数据库。

set -Eeuo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TEST_DB_PATH="${PROJECT_ROOT}/data/test_fund_rotation.db"
PYTHON="${PROJECT_ROOT}/.venv/bin/python"

echo "=================================================="
echo "基金轮动 V2.0 - 历史净值采集与质量检查"
echo "=================================================="
echo "[1/4] Source项目目录：${PROJECT_ROOT}"

if [[ ! -x "${PYTHON}" ]]; then
    echo "[失败] Source虚拟环境Python不存在或不可执行：${PYTHON}" >&2
    exit 1
fi

if [[ ! -f "${TEST_DB_PATH}" ]]; then
    echo "[失败] Source测试数据库不存在：${TEST_DB_PATH}" >&2
    echo "[保护] 不自动创建数据库，也不会连接生产数据库。" >&2
    exit 1
fi

# 强制固定到Source测试库，避免误操作正式生产数据库。
export FUND_ROTATION_DB_PATH="${TEST_DB_PATH}"
cd "${PROJECT_ROOT}"

echo
echo "[2/4] 检查Python语法..."
"${PYTHON}" -m compileall -q src
echo "[通过] src目录全部Python模块语法检查通过。"

echo
echo "[3/4] 采集ETF历史正式净值..."
echo "数据库：${FUND_ROTATION_DB_PATH}"
if ! "${PYTHON}" -m src.fetch_nav_history "$@"; then
    echo "[失败] 历史净值采集未完整成功，流水线停止。" >&2
    echo "[提示] 已成功取得的数据可能已按UPSERT写入测试库；请检查采集日志。" >&2
    exit 1
fi

echo
echo "[4/4] 执行历史净值数据质量检查..."
if ! "${PYTHON}" -m src.validate_nav; then
    echo "[失败] 净值质量检查发现ERROR或检查无法完成，流水线停止。" >&2
    exit 1
fi

echo
echo "=================================================="
echo "[成功] 历史净值采集与质量检查流水线完成。"
echo "[说明] WARNING会显示但默认不阻断；ERROR会使流水线失败退出。"
echo "测试数据库：${FUND_ROTATION_DB_PATH}"
echo "=================================================="
