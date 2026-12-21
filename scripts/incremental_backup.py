"""Create and verify deduplicated MathBank backup snapshots."""

import argparse
import json
from pathlib import Path
import sqlite3
from zipfile import BadZipFile
from zlib import error as CompressionError

from mathbank.incremental_backup import (
    create_incremental_backup,
    list_incremental_backups,
    materialize_incremental_backup,
    seed_incremental_backup,
)
from mathbank.paths import INCREMENTAL_BACKUP_DIR


def main():
    parser = argparse.ArgumentParser(description="题库增量备份与重建")
    parser.add_argument("--store", type=Path, default=INCREMENTAL_BACKUP_DIR, help="增量备份目录")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("create", help="保存当前题库的完整恢复点，复用现有内容块")
    commands.add_parser("list", help="列出已有恢复点")
    seed = commands.add_parser("seed", help="从已验证的完整 ZIP 导入基线")
    seed.add_argument("archive", type=Path)
    materialize = commands.add_parser("materialize", help="重建标准完整 ZIP 并验证")
    materialize.add_argument("snapshot", help="恢复点文件名")
    materialize.add_argument("output", type=Path, help="尚不存在的 ZIP 输出路径")
    args = parser.parse_args()
    try:
        if args.action == "create":
            result = create_incremental_backup(store=args.store)
        elif args.action == "list":
            result = list_incremental_backups(args.store)
        elif args.action == "seed":
            result = seed_incremental_backup(args.archive, store=args.store)
        else:
            result = {"archive": str(materialize_incremental_backup(args.snapshot, args.output, store=args.store))}
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, EOFError, sqlite3.Error,
            BadZipFile, CompressionError) as error:
        parser.exit(1, f"增量备份操作未完成：{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
