"""Run one daily official CSI 000922 constituent-weight collection attempt."""
from __future__ import annotations

from src.DT0.dt0_1_db import connect
from src.DT1.index_weights import collect_latest_weight_snapshot, initialize_index_weight_schema


def main() -> None:
    conn = connect()
    try:
        initialize_index_weight_schema(conn)
        result = collect_latest_weight_snapshot(conn)
    finally:
        conn.close()

    print("=" * 72)
    print("中证红利（000922）官方样本权重单次采集")
    print("=" * 72)
    print(f"审计批次：{result.audit_id}")
    print(f"状态：{result.status}")
    print(f"权重日期：{result.weight_date or '未取得'}")
    print(f"记录数量：{result.row_count}")
    print(f"说明：{result.message}")


if __name__ == "__main__":
    main()
