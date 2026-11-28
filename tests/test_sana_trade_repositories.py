import unittest
from decimal import Decimal
from uuid import uuid4

from sana_core import (
    BusinessContext, InventoryRepository, ProductRepository,
    PartyRoleRepository, TradeRepositoryError,
)


class Cursor:
    def __init__(self, one=None, many=None, sequence=None):
        self.one = one
        self.many = many or []
        self.sequence = list(sequence or [])
        self.sql = None
        self.params = None
        self.closed = False
    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params
    def fetchone(self):
        if self.sequence:
            return self.sequence.pop(0)
        return self.one
    def fetchall(self):
        return self.many
    def close(self):
        self.closed = True


class Connection:
    def __init__(self, cursor):
        self.c = cursor
        self.committed = False
        self.closed = False
    def cursor(self):
        return self.c
    def commit(self):
        self.committed = True
    def close(self):
        self.closed = True


class TradeRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.business = uuid4()
        self.context = BusinessContext(self.business, uuid4(), "trade-test")

    def test_product_create_is_scoped_and_caller_owned(self):
        product_id = uuid4()
        cursor = Cursor((product_id,))
        connection = Connection(cursor)
        result = ProductRepository().create(
            connection, self.context, sku=" FAB-1 ", name=" Fabric ",
            base_unit_code="m", tracking_mode="roll")
        self.assertEqual(result, product_id)
        self.assertEqual(cursor.params[0], str(self.business))
        self.assertEqual(cursor.params[2:5], ("FAB-1", "Fabric", None))
        self.assertFalse(connection.committed)
        self.assertTrue(cursor.closed)

    def test_product_rejects_unsupported_tracking_mode(self):
        with self.assertRaises(TradeRepositoryError):
            ProductRepository().create(Connection(Cursor()), self.context,
                                       sku="A", name="A", base_unit_code="ea",
                                       tracking_mode="unknown")

    def test_party_role_is_business_scoped(self):
        role_id = uuid4()
        cursor = Cursor((role_id,))
        result = PartyRoleRepository().assign(Connection(cursor), self.context,
                                              party_id=uuid4(), role_code="supplier")
        self.assertEqual(result, role_id)
        self.assertEqual(cursor.params[0], str(self.business))
        self.assertIn("ON CONFLICT", cursor.sql)

    def test_stock_movement_uses_decimal_and_scope(self):
        movement_id = uuid4()
        cursor = Cursor((movement_id,))
        connection = Connection(cursor)
        result = InventoryRepository().record_movement(
            connection, self.context, product_id=uuid4(), warehouse_id=uuid4(),
            movement_type="receipt", quantity="12.375", unit_code="m",
            source_module="purchases", idempotency_key="receipt-1")
        self.assertEqual(result, movement_id)
        self.assertEqual(cursor.params[0], str(self.business))
        self.assertEqual(cursor.params[5], Decimal("12.375"))
        self.assertFalse(connection.committed)

    def test_stock_movement_idempotent_replay_must_match_snapshot(self):
        movement_id = uuid4()
        product_id, warehouse_id = uuid4(), uuid4()
        old = (movement_id, product_id, None, warehouse_id, "receipt",
               Decimal("5.000"), "m", "purchases", None, None, None)
        cursor = Cursor(sequence=[None, old])
        result = InventoryRepository().record_movement(
            Connection(cursor), self.context, product_id=product_id,
            warehouse_id=warehouse_id, movement_type="receipt", quantity=5,
            unit_code="m", source_module="purchases", idempotency_key="same-key")
        self.assertEqual(result, movement_id)

    def test_stock_movement_rejects_excess_precision(self):
        with self.assertRaises(TradeRepositoryError):
            InventoryRepository().record_movement(
                Connection(Cursor()), self.context, product_id=uuid4(),
                warehouse_id=uuid4(), movement_type="receipt", quantity="1.2345",
                unit_code="m", source_module="purchases", idempotency_key="bad-precision")


if __name__ == "__main__":
    unittest.main()
