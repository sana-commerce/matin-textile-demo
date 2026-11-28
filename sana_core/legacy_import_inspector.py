"""Read-only SQLite legacy-data inspection for a controlled SANA import.

This module deliberately performs no target writes and never mutates the source.
The report is a precondition check, not an importer or migration approval.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional


LEGACY_TABLES = (
    "users", "customers", "suppliers", "factories", "products", "dye_lots",
    "rolls", "orders", "order_items", "invoices", "payments", "checks",
    "audit_logs", "portal_accounts", "portal_requests", "portal_web_orders",
    "portal_web_order_items", "portal_registration_otps",
)


@dataclass(frozen=True)
class LegacyTableSnapshot:
    table: str
    row_count: int
    sha256: str


@dataclass(frozen=True)
class LegacyFinancialSnapshot:
    invoice_count: int
    invoice_totals_by_currency: tuple[tuple[str, int, int], ...]
    payment_count: int
    payment_totals_by_currency: tuple[tuple[str, int, int], ...]
    overpaid_invoice_count: int
    invoice_order_mismatch_count: int


@dataclass(frozen=True)
class LegacyInventorySnapshot:
    roll_count: int
    total_length: Decimal
    by_status: tuple[tuple[str, int, Decimal], ...]
    order_item_count: int
    order_item_quantity: Decimal
    referenced_roll_count: int


@dataclass(frozen=True)
class LegacyImportDryRunReport:
    source_schema_version: Optional[str]
    tables: tuple[LegacyTableSnapshot, ...]
    missing_tables: tuple[str, ...]
    foreign_key_violations: tuple[tuple[object, ...], ...]
    financial: LegacyFinancialSnapshot
    inventory: LegacyInventorySnapshot
    warnings: tuple[str, ...]

    @property
    def ready_for_mapping_design(self) -> bool:
        required = {"customers", "products", "orders", "order_items", "invoices", "payments", "rolls"}
        present = {item.table for item in self.tables}
        return required.issubset(present) and not self.foreign_key_violations and not self.warnings


class LegacyImportInspectionError(ValueError):
    """The legacy SQLite source cannot be safely inspected."""


def _decimal(value, label: str) -> Decimal:
    try:
        result = Decimal(str(value if value is not None else 0))
    except (InvalidOperation, ValueError):
        raise LegacyImportInspectionError(f"Invalid numeric value in {label}.") from None
    if not result.is_finite():
        raise LegacyImportInspectionError(f"Non-finite numeric value in {label}.")
    return result


def _table_columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [str(row[1]) for row in rows]


def _table_digest(connection: sqlite3.Connection, table: str, columns: list[str]) -> tuple[int, str]:
    if not columns:
        return 0, hashlib.sha256(b"").hexdigest()
    quoted = ",".join('"' + name.replace('"', '""') + '"' for name in columns)
    cursor = connection.cursor()
    digest = hashlib.sha256()
    count = 0
    try:
        cursor.execute(f'SELECT {quoted} FROM "{table}" ORDER BY rowid')
        while True:
            rows = cursor.fetchmany(1000)
            if not rows:
                break
            for row in rows:
                encoded = json.dumps(list(row), ensure_ascii=False, sort_keys=True,
                                     default=str, separators=(",", ":")).encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
                count += 1
    finally:
        cursor.close()
    return count, digest.hexdigest()


def inspect_legacy_sqlite(connection: sqlite3.Connection) -> LegacyImportDryRunReport:
    """Inspect a caller-opened read-only SQLite connection without writing to it."""
    if not isinstance(connection, sqlite3.Connection):
        raise LegacyImportInspectionError("A SQLite connection is required.")
    previous_query_only = int(connection.execute("PRAGMA query_only").fetchone()[0])
    had_transaction = connection.in_transaction
    if had_transaction:
        connection.execute("SAVEPOINT sana_legacy_inspection")
    else:
        connection.execute("BEGIN")
    try:
        connection.execute("PRAGMA query_only=ON")
        existing = {
            str(row[0]) for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        snapshots = []
        missing = []
        warnings = []
        for table in LEGACY_TABLES:
            if table not in existing:
                missing.append(table)
                continue
            columns = _table_columns(connection, table)
            count, digest = _table_digest(connection, table, columns)
            snapshots.append(LegacyTableSnapshot(table, count, digest))

        required_core = {"customers", "products", "orders", "order_items", "invoices",
                         "payments", "rolls"}
        absent_core = sorted(required_core.intersection(missing))
        if absent_core:
            warnings.append("Core source tables are absent: " + ", ".join(absent_core))

        fk_rows = connection.execute("PRAGMA foreign_key_check").fetchall()
        fk_violations = tuple(tuple(row) for row in fk_rows)

        schema_version = None
        if "schema_meta" in existing:
            cols = _table_columns(connection, "schema_meta")
            if "version" in cols:
                row = connection.execute("SELECT version FROM schema_meta LIMIT 1").fetchone()
                schema_version = str(row[0]) if row else None

        financial = LegacyFinancialSnapshot(0, (), 0, (), 0, 0)
        if {"invoices", "payments", "orders", "order_items"}.issubset(existing):
            invoice_rows = connection.execute(
                """SELECT currency,COUNT(*),COALESCE(SUM(total),0)
                   FROM invoices GROUP BY currency ORDER BY currency"""
            ).fetchall()
            invoice_totals = tuple((str(r[0]), int(r[1]), int(r[2])) for r in invoice_rows)
            invoice_count = sum(item[1] for item in invoice_totals)
            payment_rows = connection.execute(
                """SELECT i.currency,COUNT(p.id),COALESCE(SUM(p.amount),0)
                   FROM payments p JOIN invoices i ON i.id=p.invoice_id
                   WHERE p.status NOT IN ('void','cancelled')
                   GROUP BY i.currency ORDER BY i.currency"""
            ).fetchall()
            payment_totals = tuple((str(r[0]), int(r[1]), int(r[2])) for r in payment_rows)
            payment_count = sum(item[1] for item in payment_totals)
            overpaid = connection.execute(
                """SELECT COUNT(*) FROM (
                     SELECT i.id FROM invoices i LEFT JOIN payments p ON p.invoice_id=i.id
                     GROUP BY i.id,i.total
                     HAVING COALESCE(SUM(CASE WHEN p.status NOT IN ('void','cancelled')
                                              THEN p.amount ELSE 0 END),0)>i.total
                   ) x"""
            ).fetchone()[0]
            mismatch = connection.execute(
                """SELECT COUNT(*) FROM invoices i
                   JOIN orders o ON o.id=i.order_id
                   LEFT JOIN (
                     SELECT order_id,SUM(total) AS items_total FROM order_items GROUP BY order_id
                   ) x ON x.order_id=o.id
                   WHERE COALESCE(x.items_total,0)<>i.total"""
            ).fetchone()[0]
            financial = LegacyFinancialSnapshot(
                invoice_count, invoice_totals, payment_count, payment_totals,
                int(overpaid), int(mismatch)
            )
            if overpaid:
                warnings.append(f"{overpaid} invoice(s) have payments exceeding invoice totals.")
            if mismatch:
                warnings.append(f"{mismatch} invoice(s) do not reconcile to their order-item totals.")

        inventory = LegacyInventorySnapshot(0, Decimal("0"), (), 0, Decimal("0"), 0)
        if "rolls" in existing:
            rows = connection.execute(
                """SELECT status,COUNT(*),COALESCE(SUM(length_m),0)
                   FROM rolls GROUP BY status ORDER BY status"""
            ).fetchall()
            by_status = tuple((str(r[0]), int(r[1]), _decimal(r[2], "rolls.length_m"))
                              for r in rows)
            roll_count = sum(item[1] for item in by_status)
            total_length = sum((item[2] for item in by_status), Decimal("0"))
            item_count = 0
            item_quantity = Decimal("0")
            referenced = 0
            if "order_items" in existing:
                row = connection.execute(
                    """SELECT COUNT(*),COALESCE(SUM(quantity_m),0),
                              COUNT(roll_id) FROM order_items"""
                ).fetchone()
                item_count, item_quantity, referenced = int(row[0]), _decimal(row[1], "order_items.quantity_m"), int(row[2])
            inventory = LegacyInventorySnapshot(
                roll_count, total_length, by_status, item_count, item_quantity, referenced
            )

        if fk_violations:
            warnings.append(f"SQLite reports {len(fk_violations)} foreign-key violation(s).")
        return LegacyImportDryRunReport(
            schema_version, tuple(snapshots), tuple(missing), fk_violations,
            financial, inventory, tuple(warnings)
        )
    finally:
        if had_transaction:
            connection.execute("ROLLBACK TO SAVEPOINT sana_legacy_inspection")
            connection.execute("RELEASE SAVEPOINT sana_legacy_inspection")
        else:
            connection.rollback()
        if not previous_query_only:
            connection.execute("PRAGMA query_only=OFF")
