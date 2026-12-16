#!/usr/bin/env bash
# 基金轮动 V2.0 - 历史净值采集与质量检查流水线
# 仅允许操作 Source 项目的测试数据库，不触碰生产数据库。

set -Eeuo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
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

if [[ -L "${PROJECT_ROOT}/data" || -L "${TEST_DB_PATH}" ]]; then
    echo "[失败] data目录或测试数据库是符号链接，拒绝继续以防误连生产库。" >&2
    exit 1
fi

if [[ ! -f "${TEST_DB_PATH}" ]]; then
    echo "[失败] Source测试数据库不存在：${TEST_DB_PATH}" >&2
    echo "[保护] 不自动创建数据库，也不会连接生产数据库。" >&2
    exit 1
fi

REAL_PROJECT_ROOT="$(realpath -e -- "${PROJECT_ROOT}")"
REAL_TEST_DB_PATH="$(realpath -e -- "${TEST_DB_PATH}")"
EXPECTED_TEST_DB_PATH="${REAL_PROJECT_ROOT}/data/test_fund_rotation.db"
if [[ "${REAL_TEST_DB_PATH}" != "${EXPECTED_TEST_DB_PATH}" ]]; then
    echo "[失败] 测试数据库实际路径不在Source项目data目录中。" >&2
    echo "[保护] 期望：${EXPECTED_TEST_DB_PATH}" >&2
    echo "[保护] 实际：${REAL_TEST_DB_PATH}" >&2
    exit 1
fi

# 强制固定到Source测试库，避免误操作正式生产数据库。
export FUND_ROTATION_DB_PATH="${EXPECTED_TEST_DB_PATH}"
cd "${PROJECT_ROOT}"

LOG_DIR="${PROJECT_ROOT}/OutPut/logs"
mkdir -p "${LOG_DIR}"
LOG_FILE="${LOG_DIR}/nav_pipeline_$(date +%Y%m%d_%H%M%S).log"
exec > >(tee -a "${LOG_FILE}") 2>&1
echo "[日志] 本次运行日志：${LOG_FILE}"
trap 'status=$?; echo "[异常退出] 脚本行号：${LINENO}，退出码：${status}" >&2' ERR

echo
echo "[2/4] 检查Python语法..."
if ! "${PYTHON}" -m compileall -q src; then
    echo "[失败] src目录Python语法检查失败，流水线停止。" >&2
    exit 1
fi
echo "[通过] src目录全部Python模块语法检查通过。"

echo
echo "[3/4] 采集ETF历史正式净值..."
echo "数据库：${FUND_ROTATION_DB_PATH}"
if ! "${PYTHON}" -m src.DT1.fetch_nav_history "$@"; then
    echo "[失败] 历史净值采集未完整成功，流水线停止。" >&2
    echo "[提示] 已成功取得的数据可能已按UPSERT写入测试库；请检查采集日志。" >&2
    exit 1
fi

echo
echo "[4/4] 执行历史净值数据质量检查..."
if ! "${PYTHON}" -m src.DT2.validate_nav; then
    echo "[失败] 净值质量检查发现ERROR或检查无法完成，流水线停止。" >&2
    exit 1
fi

echo
echo "=================================================="
echo "[成功] 历史净值采集与质量检查流水线完成。"
echo "[说明] WARNING会显示但默认不阻断；ERROR会使流水线失败退出。"
echo "测试数据库：${FUND_ROTATION_DB_PATH}"
echo "=================================================="
