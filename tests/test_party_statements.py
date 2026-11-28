"""Unit tests for party statement balance semantics."""
import unittest
from datetime import date
from uuid import uuid4

from sana_accounting.statements import (
    PartyStatementError, _Event, _assemble, _cash_balance_delta,
)


class PartyStatementAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.ledger = uuid4()
        self.party = uuid4()

    def test_opening_running_and_closing_balances_per_currency(self):
        events = [
            _Event("invoice-1", date(2026, 1, 1), "0", "obligation_created",
                   "Invoice", "IRR", 1000, 1000),
            _Event("cash-1", date(2026, 1, 5), "1", "cash_movement",
                   "Cash received", "IRR", 300, 0, informational=True),
            _Event("allocation-1", date(2026, 1, 5), "2", "settlement_allocated",
                   "Allocated", "IRR", 300, -300),
            _Event("reversal-1", date(2026, 1, 8), "0", "settlement_reversed",
                   "Reversed", "IRR", 100, 100),
            _Event("usd-invoice", date(2026, 1, 9), "0", "obligation_created",
                   "USD Invoice", "USD", 50, 50),
        ]
        statement = _assemble(self.ledger, self.party, date(2026, 1, 5),
                              date(2026, 1, 8), events)
        self.assertEqual(statement.opening_balances, {"IRR": 1000})
        self.assertEqual([e.entry_id for e in statement.entries],
                         ["cash-1", "allocation-1", "reversal-1"])
        self.assertEqual([e.balance_minor for e in statement.entries],
                         [1000, 700, 800])
        self.assertTrue(statement.entries[0].informational)
        self.assertEqual(statement.closing_balances, {"IRR": 800})

    def test_payable_balance_is_negative_and_payment_reduces_it(self):
        events = [
            _Event("bill", date(2026, 2, 1), "0", "obligation_created",
                   "Supplier bill", "IRR", 900, -900),
            _Event("payment", date(2026, 2, 2), "0", "settlement_allocated",
                   "Payment allocated", "IRR", 400, 400),
        ]
        statement = _assemble(self.ledger, self.party, None, None, events)
        self.assertEqual([e.balance_minor for e in statement.entries], [-900, -500])
        self.assertEqual(statement.closing_balances, {"IRR": -500})


    def test_unallocated_advances_change_balance_but_memo_cash_does_not(self):
        events = [
            _Event("customer-advance", date(2026, 4, 1), "1", "cash_movement",
                   "Unallocated receipt", "IRR", 500, -500),
            _Event("supplier-advance", date(2026, 4, 2), "1", "cash_movement",
                   "Unallocated payment", "IRR", 200, 200),
            _Event("allocated-receipt", date(2026, 4, 3), "1", "cash_movement",
                   "Receipt allocated to invoice", "IRR", 300, 0, informational=True),
            _Event("refund", date(2026, 4, 4), "1", "cash_movement",
                   "Refund paired with reversal", "IRR", 100, 0, informational=True),
        ]
        statement = _assemble(self.ledger, self.party, None, None, events)
        self.assertEqual([e.balance_minor for e in statement.entries],
                         [-500, -300, -300, -300])
        self.assertEqual(statement.closing_balances, {"IRR": -300})
        self.assertTrue(statement.entries[2].informational)
        self.assertTrue(statement.entries[3].informational)


    def test_cash_advance_delta_excludes_allocated_and_refund_amounts(self):
        self.assertEqual(_cash_balance_delta("I", 1200, 700, "confirmed", "manual"), -500)
        self.assertEqual(_cash_balance_delta("O", 1200, 700, "confirmed", "manual"), 500)
        self.assertEqual(_cash_balance_delta("I", 700, 700, "confirmed", "manual"), 0)
        self.assertEqual(_cash_balance_delta("O", 400, 0, "confirmed", "settlement_refund"), 0)
        self.assertEqual(_cash_balance_delta("I", 400, 0, "recorded", "manual"), 0)

    def test_rejects_inverted_date_range(self):
        with self.assertRaises(PartyStatementError):
            _assemble(self.ledger, self.party, date(2026, 3, 2),
                      date(2026, 3, 1), [])


if __name__ == "__main__":
    unittest.main()
