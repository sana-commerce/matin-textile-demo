import unittest
from decimal import Decimal
from uuid import uuid4

from sana_core import BusinessContext, InventoryRepository, TradeRepositoryError
from sana_core.trade_repositories import StockBalanceRecord


class ScriptCursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.sql = []
    def execute(self, sql, params=None):
        self.sql.append((sql, params))
    def fetchone(self):
        return self.rows.pop(0)
    def close(self):
        pass


class ScriptConnection:
    def __init__(self, cursors):
        self.cursors = list(cursors)
    def cursor(self):
        return self.cursors.pop(0)


class SafeInventoryRepository(InventoryRepository):
    def __init__(self, balance=None):
        self.balance = balance
        self.recorded = None
    def record_movement(self, connection, context, **kwargs):
        self.recorded = kwargs
        return uuid4()
    def get_balance(self, connection, context, **kwargs):
        return self.balance


class PhysicalStockMovementTests(unittest.TestCase):
    def setUp(self):
        self.context = BusinessContext(uuid4(), uuid4(), "stock-test")
        self.product, self.warehouse = uuid4(), uuid4()

    def _args(self, movement_type="receipt"):
        return dict(product_id=self.product, warehouse_id=self.warehouse,
                    movement_type=movement_type, quantity=Decimal("2.5"),
                    unit_code="m", source_module="warehouse",
                    idempotency_key="stock-event-1")

    def test_locks_product_and_records_physical_receipt(self):
        lock = ScriptCursor([("m", True), (True,)])
        conn = ScriptConnection([lock])
        repo = SafeInventoryRepository()
        movement_id = repo.record_physical_movement(conn, self.context, **self._args())
        self.assertIsNotNone(movement_id)
        self.assertIn("FOR UPDATE", lock.sql[0][0])
        self.assertEqual(repo.recorded["movement_type"], "receipt")

    def test_rejects_consuming_stock_reserved_for_other_orders(self):
        lock = ScriptCursor([("m", True), (True,)])
        conn = ScriptConnection([lock])
        fully_reserved = StockBalanceRecord(
            self.product, self.warehouse, None, "m",
            Decimal("10"), Decimal("10"), Decimal("-0.5"))
        repo = SafeInventoryRepository(fully_reserved)
        with self.assertRaisesRegex(TradeRepositoryError, "available stock"):
            repo.record_physical_movement(conn, self.context, **self._args("issue"))
        self.assertEqual(repo.recorded["movement_type"], "issue")

    def test_rejects_wrong_unit_before_writing(self):
        lock = ScriptCursor([("piece", True)])
        conn = ScriptConnection([lock])
        repo = SafeInventoryRepository()
        with self.assertRaises(TradeRepositoryError):
            repo.record_physical_movement(conn, self.context, **self._args())
        self.assertIsNone(repo.recorded)

    def test_rejects_outbound_that_would_make_stock_negative(self):
        lock = ScriptCursor([("m", True), (True,)])
        conn = ScriptConnection([lock])
        negative = StockBalanceRecord(self.product, self.warehouse, None, "m",
                                      Decimal("-0.5"), Decimal(0), Decimal("-0.5"))
        repo = SafeInventoryRepository(negative)
        with self.assertRaisesRegex(TradeRepositoryError, "Insufficient available stock"):
            repo.record_physical_movement(conn, self.context, **self._args("issue"))
        self.assertEqual(repo.recorded["movement_type"], "issue")
        sql = [statement for statement, _ in lock.sql]
        self.assertTrue(any(statement.startswith("ROLLBACK TO SAVEPOINT") for statement in sql))
        self.assertTrue(any(statement.startswith("RELEASE SAVEPOINT") for statement in sql))


if __name__ == "__main__":
    unittest.main()
