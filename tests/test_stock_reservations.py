import unittest
from decimal import Decimal
from uuid import uuid4

from sana_core import BusinessContext, InventoryRepository, TradeRepositoryError
from sana_core.trade_repositories import StockBalanceRecord


class Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.sql = []
    def execute(self, sql, params=None):
        self.sql.append((sql, params))
    def fetchone(self):
        return self.rows.pop(0) if self.rows else None
    def close(self):
        pass


class Connection:
    def __init__(self, cursor):
        self.c = cursor
    def cursor(self):
        return self.c


class InventoryStub(InventoryRepository):
    def __init__(self, balance):
        self.balance = balance
        self.calls = []
        self.fail_on_call = None
    def get_balance(self, *args, **kwargs):
        return self.balance
    def record_physical_movement(self, connection, context, **kwargs):
        self.calls.append(kwargs)
        if self.fail_on_call == len(self.calls):
            raise TradeRepositoryError("simulated movement failure")
        return uuid4()


class StockReservationTests(unittest.TestCase):
    def setUp(self):
        self.context = BusinessContext(uuid4(), uuid4(), "reservation-test")
        self.product, self.warehouse, self.source = uuid4(), uuid4(), uuid4()
        self.reservation = uuid4()

    def _balance(self, available):
        return StockBalanceRecord(self.product, self.warehouse, None, "m",
                                  Decimal("10"), Decimal("0"),
                                  Decimal(str(available)))

    def test_reserve_checks_available_quantity_before_insert(self):
        cur = Cursor([("m", True), (True,)])
        repo = InventoryStub(self._balance("2"))
        with self.assertRaisesRegex(TradeRepositoryError, "Insufficient available stock"):
            repo.reserve(Connection(cur), self.context, product_id=self.product,
                         warehouse_id=self.warehouse, quantity="3", unit_code="m",
                         source_module="sales", source_type="order",
                         source_id=self.source, idempotency_key="reserve-1")
        self.assertEqual(len(cur.sql), 2)

    def test_reservation_idempotent_replay_checks_full_snapshot(self):
        old = (self.reservation, self.product, None, self.warehouse,
               Decimal("2.000"), "m", "sales", "order", self.source, None)
        cur = Cursor([("m", True), (True,), old])
        repo = InventoryStub(self._balance("10"))
        result = repo.reserve(Connection(cur), self.context, product_id=self.product,
                              warehouse_id=self.warehouse, quantity="2", unit_code="m",
                              source_module="sales", source_type="order",
                              source_id=self.source, idempotency_key="reserve-1")
        self.assertEqual(result, self.reservation)
        self.assertEqual(len(cur.sql), 3)

    def test_transfer_is_two_sided_and_atomic(self):
        cur = Cursor()
        repo = InventoryStub(self._balance("10"))
        repo.transfer(Connection(cur), self.context, product_id=self.product,
                      source_warehouse_id=self.warehouse,
                      destination_warehouse_id=uuid4(), quantity="2", unit_code="m",
                      idempotency_key="transfer-1")
        self.assertEqual([x["movement_type"] for x in repo.calls],
                         ["transfer_out", "transfer_in"])
        self.assertTrue(any(s.startswith("RELEASE SAVEPOINT") for s, _ in cur.sql))

    def test_transfer_rolls_back_both_sides_if_second_leg_fails(self):
        cur = Cursor()
        repo = InventoryStub(self._balance("10"))
        repo.fail_on_call = 2
        with self.assertRaisesRegex(TradeRepositoryError, "simulated"):
            repo.transfer(Connection(cur), self.context, product_id=self.product,
                          source_warehouse_id=self.warehouse,
                          destination_warehouse_id=uuid4(), quantity="2", unit_code="m",
                          idempotency_key="transfer-2")
        self.assertTrue(any(s.startswith("ROLLBACK TO SAVEPOINT") for s, _ in cur.sql))


if __name__ == "__main__":
    unittest.main()
