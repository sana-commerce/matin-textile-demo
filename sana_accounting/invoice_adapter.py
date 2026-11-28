"""Source-neutral adapter from posted sales/purchase documents to obligations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional
from uuid import UUID

from .obligations import Obligation, ObligationError, ObligationService


@dataclass(frozen=True)
class InvoiceObligationSource:
    """A trusted, already-posted invoice snapshot supplied by its owning engine."""
    ledger_id: UUID
    party_id: UUID
    source_module: str
    source_id: UUID
    invoice_number: str
    status: str
    issue_date: date
    currency: str
    total_minor: int
    due_date: Optional[date] = None
    description: Optional[str] = None


class InvoiceObligationAdapter:
    """Create exactly one receivable/payable obligation per source invoice.

    The adapter deliberately does not read sales/purchase tables. The owning
    engine supplies a validated invoice snapshot, keeping accounting independent
    from the evolving schemas of individual business modules.
    """
    ALLOWED_MODULES = {"sales": "receivable", "purchases": "payable"}

    def __init__(self, obligation_service: ObligationService):
        self._obligations = obligation_service

    @classmethod
    def validate(cls, source: InvoiceObligationSource) -> None:
        if source.source_module not in cls.ALLOWED_MODULES:
            raise ObligationError("Invoice source module must be sales or purchases.")
        if source.status not in ("posted", "confirmed"):
            raise ObligationError("Only posted or confirmed invoices create obligations.")
        if type(source.total_minor) is not int or source.total_minor <= 0:
            raise ObligationError("Invoice total must be a positive integer in minor units.")
        if len(source.currency.strip()) != 3:
            raise ObligationError("A three-letter invoice currency is required.")
        if not source.invoice_number.strip():
            raise ObligationError("Invoice number is required.")
        if not isinstance(source.issue_date, date):
            raise ObligationError("Invoice issue date is required.")
        if source.due_date is not None and source.due_date < source.issue_date:
            raise ObligationError("Invoice due date cannot precede its issue date.")

    def create_from_invoice(self, source: InvoiceObligationSource, *, connection=None) -> UUID:
        self.validate(source)
        direction = self.ALLOWED_MODULES[source.source_module]
        item = Obligation(
            ledger_id=source.ledger_id,
            party_id=source.party_id,
            direction=direction,
            document_type="invoice",
            description=(source.description or f"Invoice {source.invoice_number}").strip(),
            issue_date=source.issue_date,
            currency=source.currency.strip().upper(),
            amount_minor=source.total_minor,
            due_date=source.due_date,
            document_id=source.source_id,
            document_number=source.invoice_number.strip(),
            source_module=source.source_module,
        )
        return self._obligations.create(item, connection=connection)
