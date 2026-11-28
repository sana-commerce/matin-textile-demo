"""Atomic cash-to-obligation settlement orchestration."""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from .cash import CashTransaction, CashTransactionService
from .obligations import SettlementService


class SettlementWorkflow:
    """Record a real cash movement and allocate it to an obligation atomically.

    The caller owns the transaction. A cash receipt/payment may be only partly
    allocated; any remainder remains an unallocated advance/credit.
    """

    def __init__(self, cash: CashTransactionService, settlements: SettlementService):
        self._cash = cash
        self._settlements = settlements

    def record_and_allocate(self, *, transaction: CashTransaction,
                             obligation_id: UUID, allocated_minor: int,
                             allocation_idempotency_key: str, connection,
                             created_by: Optional[UUID] = None) -> tuple[UUID, UUID, UUID]:
        if connection is None:
            raise ValueError("A caller-owned shared transaction connection is required.")
        if type(allocated_minor) is not int or allocated_minor <= 0:
            raise ValueError("Allocated amount must be a positive integer in minor units.")
        if allocated_minor > transaction.amount_minor:
            raise ValueError("Allocated amount cannot exceed the cash transaction amount.")
        if not allocation_idempotency_key or len(allocation_idempotency_key) > 120:
            raise ValueError("A stable settlement allocation idempotency key is required.")
        cash_id, journal_id = self._cash.record(transaction, connection=connection)
        allocation_id = self._settlements.allocate_cash(
            ledger_id=transaction.ledger_id,
            cash_transaction_id=cash_id,
            obligation_id=obligation_id,
            allocated_minor=allocated_minor,
            idempotency_key=allocation_idempotency_key,
            created_by=created_by or transaction.created_by,
            connection=connection,
        )
        return cash_id, journal_id, allocation_id
