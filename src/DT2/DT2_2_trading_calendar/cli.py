"""Command-line tools for importing and applying official exchange calendars."""
from __future__ import annotations

import argparse
import csv
import hashlib
from pathlib import Path

from src.DT0.dt0_1_db import connect
from .calendar import (
    import_official_calendar,
    initialize_trading_calendar_schema,
    revoke_calendar_version,
    validate_and_update_quote_audit,
    verify_calendar_version,
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_days(path: Path) -> list[tuple[str, bool]]:
    days: list[tuple[str, bool]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not {"calendar_date", "is_trading_day"}.issubset(reader.fieldnames):
            raise ValueError("CSV must contain calendar_date,is_trading_day columns")
        for line_number, row in enumerate(reader, start=2):
            raw = str(row["is_trading_day"]).strip().lower()
            if raw not in {"1", "0", "true", "false"}:
                raise ValueError(f"invalid is_trading_day at CSV line {line_number}: {raw}")
            days.append((str(row["calendar_date"]).strip(), raw in {"1", "true"}))
    return days


def _load_source_manifest(path: Path) -> list[dict[str, object]]:
    """Load supporting official source documents and hash each local original."""
    required = {"document_type", "source_url", "source_document"}
    documents: list[dict[str, object]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError(
                "source manifest must contain document_type,source_url,source_document columns"
            )
        for line_number, row in enumerate(reader, start=2):
            raw_path = Path(str(row.get("source_document", "")).strip())
            document_path = raw_path if raw_path.is_absolute() else path.parent / raw_path
            if not document_path.is_file():
                raise FileNotFoundError(
                    f"source document missing at manifest line {line_number}: {document_path}"
                )
            year_text = str(row.get("document_year") or "").strip()
            documents.append({
                "document_type": str(row.get("document_type", "")).strip(),
                "document_year": int(year_text) if year_text else None,
                "source_url": str(row.get("source_url", "")).strip(),
                "source_document_name": document_path.name,
                "source_document_sha256": _sha256(document_path),
                "notes": str(row.get("notes") or "").strip() or None,
            })
    return documents


def main() -> None:
    parser = argparse.ArgumentParser(description="官方交易所交易日历导入与行情核验")
    subparsers = parser.add_subparsers(dest="command", required=True)

    importer = subparsers.add_parser("import", help="导入官方公告整理的完整日历CSV")
    importer.add_argument("--exchange", choices=("SSE","HKEX"), required=True)
    importer.add_argument("--version", required=True, help="例如 SSE-2026-v1")
    importer.add_argument("--from-date", required=True, help="YYYY-MM-DD")
    importer.add_argument("--to-date", required=True, help="YYYY-MM-DD")
    importer.add_argument("--source-url", required=True, help="对应市场官方日历公告URL；HKEX须使用指数数据日历来源")
    importer.add_argument("--source-document", required=True, type=Path, help="主要官方日历原件")
    importer.add_argument(
        "--source-manifest", type=Path,
        help="可选的辅助官方原件清单CSV；记录年度公告、补充公告及HKEX Index Feed原件",
    )
    importer.add_argument("--csv", required=True, type=Path, help="完整日历CSV，须包含区间内每一个自然日")
    importer.add_argument("--verified-by", help="完成官方公告逐日复核的操作人")
    importer.add_argument("--verification-note", help="复核依据和备注")

    verifier = subparsers.add_parser("verify", help="复核并启用已导入的待审核日历版本")
    verifier.add_argument("--exchange", choices=("SSE","HKEX"), required=True)
    verifier.add_argument("--version", required=True)
    verifier.add_argument("--verified-by", required=True)
    verifier.add_argument("--verification-note", required=True)

    validator = subparsers.add_parser("validate", help="按已验证的官方日历核验某ETF或指数某交易日")
    validator.add_argument("--code", required=True)
    validator.add_argument("--date", required=True, help="YYYY-MM-DD")

    bulk_validator = subparsers.add_parser(
        "validate-indexes", help="按已验证的市场日历批量核验全部指数行情日期"
    )
    bulk_validator.add_argument("--code", help="可选，只核验一个指数代码")

    revoker = subparsers.add_parser("revoke", help="撤销错误或失效的日历版本并回退行情质量状态")
    revoker.add_argument("--exchange", choices=("SSE","HKEX"), required=True)
    revoker.add_argument("--version", required=True)
    revoker.add_argument("--revoked-by", required=True)
    revoker.add_argument("--reason", required=True)

    args = parser.parse_args()
    conn = connect()
    try:
        initialize_trading_calendar_schema(conn)
        conn.commit()
        if args.command == "import":
            if not args.source_document.is_file() or not args.csv.is_file():
                raise FileNotFoundError("官方公告原件或日历CSV文件不存在")
            version_id = import_official_calendar(
                conn,
                exchange=args.exchange,
                version_name=args.version,
                valid_from=args.from_date,
                valid_to=args.to_date,
                source_url=args.source_url,
                source_document_name=args.source_document.name,
                source_document_sha256=_sha256(args.source_document),
                days=_load_days(args.csv),
                verified_by=args.verified_by,
                verification_note=args.verification_note,
                source_documents=(
                    _load_source_manifest(args.source_manifest)
                    if args.source_manifest else None
                ),
            )
            print(f"[成功] 日历版本已导入：{version_id}")
            print(f"[状态] {'VERIFIED' if args.verified_by else 'PENDING_REVIEW'}")
        elif args.command == "verify":
            version_id = verify_calendar_version(
                conn, exchange=args.exchange, version_name=args.version,
                verified_by=args.verified_by, verification_note=args.verification_note,
            )
            print(f"[完成] 日历版本已复核并启用：{version_id}")
            print("[状态] VERIFIED")
            print("[说明] 未自动修改任何行情审计状态；需单独执行行情日期核验。")
        elif args.command == "validate":
            result = validate_and_update_quote_audit(conn, args.code, args.date)
            print(f"代码：{args.code} | 日期：{args.date} | 日历：{result.exchange}")
            print(f"状态：{result.status} | 原因：{result.reason} | 日历版本：{result.version_name}")
        elif args.command == "validate-indexes":
            query = """
                SELECT q.index_code,q.trade_date
                FROM daily_index_quotes q
                JOIN index_master m ON m.index_code=q.index_code
                WHERE m.enabled=1
            """
            parameters: tuple[str, ...] = ()
            if args.code:
                query += " AND q.index_code=?"
                parameters = (args.code,)
            query += " ORDER BY q.index_code,q.trade_date"
            rows = conn.execute(query, parameters).fetchall()
            totals = {"VALID": 0, "INVALID": 0, "PENDING_CALENDAR": 0}
            for code, trade_date in rows:
                result = validate_and_update_quote_audit(conn, str(code), str(trade_date))
                totals[result.status] = totals.get(result.status, 0) + 1
            print(f"[完成] 指数行情日期核验：总计 {len(rows)} 条")
            print(f"[VALID] {totals['VALID']} | [INVALID] {totals['INVALID']} | [PENDING_CALENDAR] {totals['PENDING_CALENDAR']}")
        else:
            affected = revoke_calendar_version(
                conn, exchange=args.exchange, version_name=args.version,
                revoked_by=args.revoked_by, revocation_note=args.reason,
            )
            print(f"[完成] 已撤销 {args.exchange} 日历版本 {args.version}")
            print(f"[回退] {affected} 条行情审计记录已回退为 PENDING_CALENDAR")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
