"""Command-line entry point for a strictly read-only legacy SQLite dry run."""
from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from sana_core.legacy_import_inspector import inspect_legacy_sqlite


def _json_default(value):
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"Unsupported JSON value: {type(value).__name__}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect a Matin/SANA SQLite database without modifying it."
    )
    parser.add_argument("--source", required=True, type=Path,
                        help="Path to the existing SQLite database file.")
    args = parser.parse_args(argv)
    source = args.source.expanduser().resolve()
    if not source.is_file():
        parser.error(f"SQLite source file does not exist: {source}")
    uri = source.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        report = inspect_legacy_sqlite(connection)
    finally:
        connection.close()
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2,
                     default=_json_default))
    return 0 if report.ready_for_mapping_design else 2


if __name__ == "__main__":
    raise SystemExit(main())
