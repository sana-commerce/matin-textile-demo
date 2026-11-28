"""Ledger-scoped chart-of-accounts mapping for automated business posting."""
from __future__ import annotations

from typing import Callable, Optional
from uuid import UUID


class AccountMappingError(ValueError):
    """A required posting account mapping is missing or invalid."""


MAPPING_CLASSES = {
    "accounts_receivable": "asset",
    "accounts_payable": "liability",
    "customer_advances": "liability",
    "sales_revenue": "income",
    "purchase_expense": "expense",
    "inventory_asset": "asset",
    "cost_of_goods_sold": "expense",
    "sales_discount": "expense",
    "purchase_discount": "income",
    "output_tax_payable": "liability",
    "input_tax_receivable": "asset",
    "fx_settlement_clearing": "asset",
    "fx_realized_gain": "income",
    "fx_realized_loss": "expense",
    "fx_unrealized_gain": "income",
    "fx_unrealized_loss": "expense",
}
CONTROL_MAPPINGS = {"accounts_receivable", "accounts_payable", "customer_advances"}


class LedgerAccountMappingService:
    """Read/write account purposes within one ledger; caller may share a transaction."""

    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    @staticmethod
    def _mapping_code(value: str) -> str:
        code = value.strip() if isinstance(value, str) else ""
        if code not in MAPPING_CLASSES:
            raise AccountMappingError("Unknown ledger account mapping code.")
        return code

    def set_mapping(self, *, ledger_id: UUID, mapping_code: str,
                    account_id: UUID, connection=None) -> UUID:
        code = self._mapping_code(mapping_code)
        if not isinstance(ledger_id, UUID) or not isinstance(account_id, UUID):
            raise AccountMappingError("Ledger and account identifiers must be UUID values.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO sana_ledger_account_mapping (ledger_id,mapping_code,account_id)
                   VALUES (%s,%s,%s)
                   ON CONFLICT (ledger_id,mapping_code)
                   DO UPDATE SET account_id=EXCLUDED.account_id,updated_at=now()
                   RETURNING id""",
                (str(ledger_id), code, str(account_id)),
            )
            row = cur.fetchone()
            if row is None:
                raise AccountMappingError("Account mapping could not be saved.")
            if owns_connection:
                conn.commit()
            return UUID(str(row[0]))
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()

    def get_mapping(self, *, ledger_id: UUID, mapping_code: str,
                    connection=None) -> UUID:
        code = self._mapping_code(mapping_code)
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute(
                """SELECT account_id FROM sana_ledger_account_mapping
                   WHERE ledger_id=%s AND mapping_code=%s""",
                (str(ledger_id), code),
            )
            row = cur.fetchone()
            if row is None:
                raise AccountMappingError(
                    f"Required account mapping '{code}' is not configured for this ledger."
                )
            if owns_connection:
                conn.commit()
            return UUID(str(row[0]))
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()

    def get_required_mappings(self, *, ledger_id: UUID, mapping_codes,
                              connection=None) -> dict[str, UUID]:
        codes = tuple(dict.fromkeys(self._mapping_code(code) for code in mapping_codes))
        if not codes:
            return {}
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute(
                """SELECT mapping_code,account_id FROM sana_ledger_account_mapping
                   WHERE ledger_id=%s AND mapping_code = ANY(%s)""",
                (str(ledger_id), list(codes)),
            )
            found = {row[0]: UUID(str(row[1])) for row in cur.fetchall()}
            missing = [code for code in codes if code not in found]
            if missing:
                raise AccountMappingError(
                    "Missing ledger account mappings: " + ", ".join(missing)
                )
            if owns_connection:
                conn.commit()
            return found
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
