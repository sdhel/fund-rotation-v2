
#!/bin/bash

# 基金轮动 V2.0 - SQLite 自动备份

set -Eeuo pipefail

PROJECT_DIR="/opt/fund_rotation"
DB_PATH="$PROJECT_DIR/data/fund_rotation.db"
BACKUP_DIR="$PROJECT_DIR/BackUp"
DATE=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="$BACKUP_DIR/fund_rotation_$DATE.db"

echo "======================================"
echo "基金轮动 V2.0 - 数据库备份"
echo "======================================"

# 检查数据库
if [ ! -f "$DB_PATH" ]; then
    echo "[失败] 数据库文件不存在：$DB_PATH"
    exit 1
fi

# 创建备份目录
mkdir -p "$BACKUP_DIR"

# 使用 SQLite 在线备份 API
python - "$DB_PATH" "$BACKUP_FILE" <<'PY'
import sqlite3
import sys
from pathlib import Path

source_path = Path(sys.argv[1])
backup_path = Path(sys.argv[2])

source = sqlite3.connect(source_path)
target = sqlite3.connect(backup_path)

try:
    source.backup(target)
    result = target.execute("PRAGMA integrity_check").fetchone()

    if result is None or result[0] != "ok":
        raise RuntimeError(f"备份完整性检查失败：{result}")

    count = target.execute(
        "SELECT COUNT(*) FROM daily_nav"
    ).fetchone()

    print(f"[成功] 净值记录：{count[0] if count else 0}")
finally:
    target.close()
    source.close()
PY

# 再次检查备份文件
if [ ! -s "$BACKUP_FILE" ]; then
    echo "[失败] 备份文件不存在或为空"
    exit 1
fi

echo "[成功] 备份完成：$BACKUP_FILE"

# 保留最近30天备份
find "$BACKUP_DIR" -maxdepth 1 \
    -type f -name 'fund_rotation_*.db' \
    -mtime +30 -delete

echo "[成功] 30天以外的旧备份清理完成"
echo "======================================"