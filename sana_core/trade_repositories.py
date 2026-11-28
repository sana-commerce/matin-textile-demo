"""Caller-transaction-owned repositories for the SANA trade domain."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional
from uuid import UUID, uuid4

from .context import BusinessContext
from .repositories import RepositoryError, _scope


class TradeRepositoryError(RepositoryError):
    """Trade-domain validation or idempotency conflict."""


@dataclass(frozen=True)
class ProductRecord:
    id: UUID
    sku: str
    name: str
    base_unit_code: str
    tracking_mode: str
    is_active: bool


@dataclass(frozen=True)
class StockBalanceRecord:
    product_id: UUID
    warehouse_id: UUID
    variant_id: Optional[UUID]
    unit_code: str
    on_hand_quantity: Decimal
    reserved_quantity: Decimal
    available_quantity: Decimal


class PartyRoleRepository:
    VALID_ROLES = {"customer", "supplier", "producer", "factory", "contractor",
                   "agent", "carrier", "partner"}

    def assign(self, connection, context: BusinessContext, *, party_id: UUID,
               role_code: str) -> UUID:
        if role_code not in self.VALID_ROLES:
            raise TradeRepositoryError("Unsupported party role.")
        cur = connection.cursor()
        try:
            cur.execute(
                """INSERT INTO sana_party_role
                   (business_instance_id,party_id,role_code,is_active)
                   VALUES (%s,%s,%s,true)
                   ON CONFLICT (business_instance_id,party_id,role_code)
                   DO UPDATE SET is_active=true,valid_to=NULL
                   RETURNING id""",
                (_scope(context), str(party_id), role_code),
            )
            row = cur.fetchone()
            if row is None:
                raise TradeRepositoryError("Party role could not be assigned.")
            return UUID(str(row[0]))
        finally:
            cur.close()


class ProductRepository:
    VALID_TRACKING = {"quantity", "lot", "serial", "roll"}

    def create(self, connection, context: BusinessContext, *, sku: str, name: str,
               base_unit_code: str, tracking_mode: str = "quantity",
               category_id: Optional[UUID] = None,
               description: Optional[str] = None) -> UUID:
        sku_value = sku.strip() if isinstance(sku, str) else ""
        name_value = name.strip() if isinstance(name, str) else ""
        unit_value = base_unit_code.strip() if isinstance(base_unit_code, str) else ""
        if not sku_value or len(sku_value) > 80 or not name_value or len(name_value) > 220:
            raise TradeRepositoryError("Product SKU and name are required and must fit their limits.")
        if not unit_value or len(unit_value) > 16 or tracking_mode not in self.VALID_TRACKING:
            raise TradeRepositoryError("A valid unit and tracking mode are required.")
        cur = connection.cursor()
        try:
            cur.execute(
                """INSERT INTO sana_product
                   (business_instance_id,category_id,sku,name,description,base_unit_code,tracking_mode)
                   VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (_scope(context), str(category_id) if category_id else None,
                 sku_value, name_value, description, unit_value, tracking_mode),
            )
            return UUID(str(cur.fetchone()[0]))
        finally:
            cur.close()

    def search(self, connection, context: BusinessContext, *, query: str = "",
               limit: int = 50) -> list[ProductRecord]:
        if type(limit) is not int or not 1 <= limit <= 200:
            raise TradeRepositoryError("Product search limit must be between 1 and 200.")
        term = query.strip()
        cur = connection.cursor()
        try:
            cur.execute(
                """SELECT id,sku,name,base_unit_code,tracking_mode,is_active
                   FROM sana_product
                   WHERE business_instance_id=%s AND is_active=true
                     AND (%s='' OR sku ILIKE %s OR name ILIKE %s)
                   ORDER BY name,id LIMIT %s""",
                (_scope(context), term, f"%{term}%", f"%{term}%", limit),
            )
            return [ProductRecord(UUID(str(r[0]),), r[1], r[2], r[3], r[4], r[5])
                    for r in cur.fetchall()]
        finally:
            cur.close()


class InventoryRepository:
    VALID_MOVEMENTS = {
        "opening", "receipt", "issue", "transfer_in", "transfer_out",
        "adjustment_in", "adjustment_out", "customer_return", "supplier_return",
        "production_in", "production_out",
    }

    def record_movement(self, connection, context: BusinessContext, *,
                        product_id: UUID, warehouse_id: UUID,
                        movement_type: str, quantity: Decimal | str | int,
                        unit_code: str, source_module: str, idempotency_key: str,
                        variant_id: Optional[UUID] = None,
                        source_type: Optional[str] = None,
                        source_id: Optional[UUID] = None,
                        source_line_id: Optional[UUID] = None,
                        reason: Optional[str] = None,
                        created_by: Optional[UUID] = None) -> UUID:
        if movement_type not in self.VALID_MOVEMENTS:
            raise TradeRepositoryError("Unsupported stock movement type.")
        try:
            qty = Decimal(str(quantity))
        except (InvalidOperation, ValueError):
            raise TradeRepositoryError("Stock quantity must be a valid decimal.") from None
        if not qty.is_finite() or qty <= 0 or qty.as_tuple().exponent < -3:
            raise TradeRepositoryError("Stock quantity must be positive with at most three decimals.")
        unit = unit_code.strip() if isinstance(unit_code, str) else ""
        if not unit or len(unit) > 16 or not source_module or not idempotency_key:
            raise TradeRepositoryError("Unit, source module and idempotency key are required.")
        if len(idempotency_key) > 120:
            raise TradeRepositoryError("Idempotency key is too long.")
        scope = _scope(context)
        cur = connection.cursor()
        try:
            cur.execute(
                """INSERT INTO sana_stock_movement
                   (business_instance_id,product_id,variant_id,warehouse_id,movement_type,
                    quantity,unit_code,source_module,source_type,source_id,source_line_id,
                    idempotency_key,reason,created_by)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (business_instance_id,idempotency_key) DO NOTHING
                   RETURNING id""",
                (scope, str(product_id), str(variant_id) if variant_id else None,
                 str(warehouse_id), movement_type, qty, unit, source_module,
                 source_type, str(source_id) if source_id else None,
                 str(source_line_id) if source_line_id else None, idempotency_key,
                 reason, str(created_by) if created_by else None),
            )
            row = cur.fetchone()
            if row:
                return UUID(str(row[0]))
            cur.execute(
                """SELECT id,product_id,variant_id,warehouse_id,movement_type,
                          quantity,unit_code,source_module,source_type,source_id,source_line_id
                   FROM sana_stock_movement
                   WHERE business_instance_id=%s AND idempotency_key=%s""",
                (scope, idempotency_key),
            )
            old = cur.fetchone()
            expected = (str(product_id), str(variant_id) if variant_id else None,
                        str(warehouse_id), movement_type, qty, unit, source_module,
                        source_type, str(source_id) if source_id else None,
                        str(source_line_id) if source_line_id else None)
            actual = (str(old[1]), str(old[2]) if old[2] else None, str(old[3]),
                      old[4], Decimal(str(old[5])), old[6], old[7], old[8],
                      str(old[9]) if old[9] else None,
                      str(old[10]) if old[10] else None) if old else None
            if actual != expected:
                raise TradeRepositoryError("Idempotency key was reused for a different stock movement.")
            return UUID(str(old[0]))
        finally:
            cur.close()

    def record_physical_movement(self, connection, context: BusinessContext, *,
                                 product_id: UUID, warehouse_id: UUID,
                                 movement_type: str, quantity: Decimal | str | int,
                                 unit_code: str, source_module: str,
                                 idempotency_key: str,
                                 variant_id: Optional[UUID] = None,
                                 source_type: Optional[str] = None,
                                 source_id: Optional[UUID] = None,
                                 source_line_id: Optional[UUID] = None,
                                 reason: Optional[str] = None,
                                 created_by: Optional[UUID] = None) -> UUID:
        """Record a physical stock event safely inside the caller's transaction.

        Locking the business-scoped product row serializes movements for that
        product across warehouses/variants. If the resulting on-hand balance
        is negative, an exception is raised and the caller MUST roll back.
        """
        scope = _scope(context)
        cur = connection.cursor()
        try:
            cur.execute(
                """SELECT base_unit_code,is_active
                   FROM sana_product
                   WHERE business_instance_id=%s AND id=%s
                   FOR UPDATE""",
                (scope, str(product_id)),
            )
            product = cur.fetchone()
            if product is None or not product[1]:
                raise TradeRepositoryError("An active product in the current business is required.")
            if product[0] != unit_code:
                raise TradeRepositoryError("Movement unit must match the product base unit.")

            cur.execute(
                """SELECT is_active FROM sana_warehouse
                   WHERE business_instance_id=%s AND id=%s""",
                (scope, str(warehouse_id)),
            )
            warehouse = cur.fetchone()
            if warehouse is None or not warehouse[0]:
                raise TradeRepositoryError("An active warehouse in the current business is required.")

            if variant_id is not None:
                cur.execute(
                    """SELECT product_id,is_active FROM sana_product_variant
                       WHERE business_instance_id=%s AND id=%s""",
                    (scope, str(variant_id)),
                )
                variant = cur.fetchone()
                if variant is None or not variant[1] or str(variant[0]) != str(product_id):
                    raise TradeRepositoryError("Variant must be active and belong to the selected product.")

            savepoint = "sana_stock_" + uuid4().hex
            cur.execute(f"SAVEPOINT {savepoint}")
            try:
                movement_id = self.record_movement(
                    connection, context, product_id=product_id, warehouse_id=warehouse_id,
                    movement_type=movement_type, quantity=quantity, unit_code=unit_code,
                    source_module=source_module, idempotency_key=idempotency_key,
                    variant_id=variant_id, source_type=source_type, source_id=source_id,
                    source_line_id=source_line_id, reason=reason, created_by=created_by,
                )
                if movement_type in {"issue", "transfer_out", "adjustment_out",
                                     "supplier_return", "production_out"}:
                    balance = self.get_balance(
                        connection, context, product_id=product_id,
                        warehouse_id=warehouse_id, unit_code=unit_code,
                        variant_id=variant_id,
                    )
                    if balance.on_hand_quantity < 0:
                        raise TradeRepositoryError("Insufficient physical stock.")
                cur.execute(f"RELEASE SAVEPOINT {savepoint}")
                return movement_id
            except Exception:
                cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                cur.execute(f"RELEASE SAVEPOINT {savepoint}")
                raise
        finally:
            cur.close()

    def get_balance(self, connection, context: BusinessContext, *,
                    product_id: UUID, warehouse_id: UUID, unit_code: str,
                    variant_id: Optional[UUID] = None) -> StockBalanceRecord:
        cur = connection.cursor()
        try:
            cur.execute(
                """SELECT product_id,warehouse_id,variant_id,unit_code,
                          on_hand_quantity,reserved_quantity,available_quantity
                   FROM sana_available_stock
                   WHERE business_instance_id=%s AND product_id=%s AND warehouse_id=%s
                     AND variant_id IS NOT DISTINCT FROM %s
                     AND unit_code=%s""",
                (_scope(context), str(product_id), str(warehouse_id),
                 str(variant_id) if variant_id else None, unit_code),
            )
            row = cur.fetchone()
            if row is None:
                return StockBalanceRecord(product_id, warehouse_id, variant_id,
                                          unit_code, Decimal(0), Decimal(0), Decimal(0))
            return StockBalanceRecord(UUID(str(row[0])), UUID(str(row[1])),
                                      UUID(str(row[2])) if row[2] else None, row[3],
                                      Decimal(str(row[4])), Decimal(str(row[5])),
                                      Decimal(str(row[6])))
        finally:
            cur.close()
