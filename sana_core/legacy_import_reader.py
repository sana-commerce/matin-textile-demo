"""Read-only, deterministic row extraction from supported legacy SQLite tables."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterator


LEGACY_IMPORTABLE_TABLES = frozenset({
    "customers", "suppliers", "factories", "products", "dye_lots",
    "rolls", "orders", "order_items", "invoices", "payments", "checks",
})


@dataclass(frozen=True)
class LegacySourceRecord:
    source_table: str
    source_primary_key: str
    payload: dict[str, Any]
    payload_sha256: str


class LegacySourceReadError(ValueError):
    """A legacy source table or row cannot be safely represented."""


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"$bytes_base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, float) and not math.isfinite(value):
        raise LegacySourceReadError("Legacy source contains a non-finite numeric value.")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise LegacySourceReadError(f"Unsupported SQLite value type: {type(value).__name__}.")


def iter_legacy_records(connection: sqlite3.Connection, table: str, *,
                        batch_size: int = 500) -> Iterator[LegacySourceRecord]:
    """Yield deterministic records without committing or mutating the source DB."""
    if table not in LEGACY_IMPORTABLE_TABLES:
        raise LegacySourceReadError("The requested table is not in the legacy import allowlist.")
    if type(batch_size) is not int or not 1 <= batch_size <= 5000:
        raise LegacySourceReadError("Batch size must be between 1 and 5000.")
    previous_query_only = int(connection.execute("PRAGMA query_only").fetchone()[0])
    cursor = connection.cursor()
    previous_key: str | None = None
    try:
        connection.execute("PRAGMA query_only=ON")
        try:
            cursor.execute(f'SELECT * FROM "{table}" ORDER BY id')
        except sqlite3.Error:
            raise LegacySourceReadError(f"Allowlisted legacy table {table} is unavailable or unreadable.") from None
        columns = [item[0] for item in cursor.description or ()]
        if "id" not in columns:
            raise LegacySourceReadError(f"Legacy table {table} has no id column.")
        while True:
            rows = cursor.fetchmany(batch_size)
            if not rows:
                break
            for row in rows:
                payload = {column: _json_value(value)
                           for column, value in zip(columns, row, strict=True)}
                source_id = payload["id"]
                if source_id is None:
                    raise LegacySourceReadError(f"Legacy table {table} contains a null primary key.")
                key = str(source_id)
                if key == previous_key:
                    raise LegacySourceReadError(f"Legacy table {table} contains duplicate primary keys.")
                previous_key = key
                encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")
                yield LegacySourceRecord(table, key, payload, hashlib.sha256(encoded).hexdigest())
    finally:
        cursor.close()
        if not previous_query_only:
            connection.execute("PRAGMA query_only=OFF")
