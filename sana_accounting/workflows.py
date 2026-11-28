"""Atomic invoice-to-accounting workflow over a caller-owned core transaction.

The sales/purchase engine must validate and persist its final invoice snapshot
using the same connection before calling this workflow. This module then adds
the receivable/payable and balanced GL journal without committing the caller's
transaction.
"""
from __future__ import annotations

from datetime import date
from typing import Optional, Sequence
from uuid import UUID

from .invoice_adapter import InvoiceObligationAdapter, InvoiceObligationSource
from .obligations import ObligationService
from .posting import JournalLine, JournalPostingService


class InvoiceAccountingWorkflow:
    """Create invoice obligation and GL journal in one shared DB transaction."""

    def __init__(self, obligations: ObligationService,
                 journals: JournalPostingService):
        self._invoice_adapter = InvoiceObligationAdapter(obligations)
        self._journals = journals

    def post_invoice(self, *, source: InvoiceObligationSource,
                     fiscal_period_id: UUID, journal_no: int,
                     journal_date: date, description: str,
                     lines: Sequence[JournalLine], idempotency_key: str,
                     connection, created_by: Optional[UUID] = None) -> tuple[UUID, UUID]:
        if connection is None:
            raise ValueError("A caller-owned shared transaction connection is required.")
        InvoiceObligationAdapter.validate(source)
        obligation_id = self._invoice_adapter.create_from_invoice(
            source, connection=connection)
        journal_id = self._journals.post(
            ledger_id=source.ledger_id,
            fiscal_period_id=fiscal_period_id,
            journal_no=journal_no,
            journal_date=journal_date,
            source_module=source.source_module,
            source_type="invoice",
            source_id=source.source_id,
            description=description,
            lines=lines,
            idempotency_key=idempotency_key,
            created_by=created_by,
            connection=connection,
        )
        return obligation_id, journal_id
