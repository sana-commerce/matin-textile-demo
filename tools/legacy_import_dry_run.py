"""Command-line entry point for a strictly read-only legacy SQLite dry run."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import tempfile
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

    # SQLite backup captures a consistent snapshot, including committed WAL
    # content, while keeping the original source connection read-only.
    source_uri = source.as_uri() + "?mode=ro"
    with tempfile.TemporaryDirectory(prefix="sana-legacy-dry-run-") as directory:
        snapshot = Path(directory) / "source_snapshot.sqlite3"
        source_connection = sqlite3.connect(source_uri, uri=True)
        snapshot_connection = sqlite3.connect(snapshot)
        try:
            source_connection.backup(snapshot_connection)
        finally:
            snapshot_connection.close()
            source_connection.close()

        digest = hashlib.sha256()
        with snapshot.open("rb") as snapshot_file:
            for chunk in iter(lambda: snapshot_file.read(1024 * 1024), b""):
                digest.update(chunk)
        source_fingerprint = digest.hexdigest()

        snapshot_connection = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
        try:
            report = inspect_legacy_sqlite(snapshot_connection)
        finally:
            snapshot_connection.close()

        output = {
            "source_fingerprint": source_fingerprint,
            "inspection": asdict(report),
        }
        print(json.dumps(output, ensure_ascii=False, indent=2, default=_json_default))
        return 0 if report.ready_for_mapping_design else 2


if __name__ == "__main__":
    raise SystemExit(main())
