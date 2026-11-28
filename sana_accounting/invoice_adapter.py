"""Source-neutral adapter from posted sales/purchase documents to obligations."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional
from uuid import UUID
from .obligations import Obligation, ObligationError, ObligationService

@dataclass(frozen=True)
class InvoiceObligationSource:
    """Trusted posted invoice snapshot, including its immutable FX carrying value."""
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
    base_currency: Optional[str] = None
    base_total_minor: Optional[int] = None
    currency_minor_unit_digits: Optional[int] = None
    base_currency_minor_unit_digits: Optional[int] = None
    exchange_rate_id: Optional[UUID] = None
    exchange_rate: Optional[str] = None
    fx_rounding_mode: Optional[str] = None

class InvoiceObligationAdapter:
    """Create one receivable/payable obligation per posted source invoice."""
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
        if len(source.currency.strip()) != 3 or not source.invoice_number.strip():
            raise ObligationError("A three-letter invoice currency and invoice number are required.")
        if not isinstance(source.issue_date, date):
            raise ObligationError("Invoice issue date is required.")
        if source.due_date is not None and source.due_date < source.issue_date:
            raise ObligationError("Invoice due date cannot precede its issue date.")
        fx_values = (source.base_currency, source.base_total_minor,
                     source.currency_minor_unit_digits, source.base_currency_minor_unit_digits,
                     source.exchange_rate)
        if any(v is not None for v in fx_values):
            if (not source.base_currency or len(source.base_currency) != 3
                or type(source.base_total_minor) is not int or source.base_total_minor <= 0
                or any(type(d) is not int or not 0 <= d <= 4
                       for d in (source.currency_minor_unit_digits, source.base_currency_minor_unit_digits))):
                raise ObligationError("Invoice base-currency amount and precision snapshots are incomplete.")
            try:
                rate = Decimal(str(source.exchange_rate))
            except (InvalidOperation, TypeError, ValueError):
                raise ObligationError("Invoice FX rate snapshot is invalid.") from None
            if not rate.is_finite() or rate <= 0:
                raise ObligationError("Invoice FX rate must be positive and finite.")
            if source.currency.upper() == source.base_currency.upper():
                if (rate != 1 or source.base_total_minor != source.total_minor
                    or source.exchange_rate_id is not None or source.fx_rounding_mode is not None):
                    raise ObligationError("Base-currency invoice snapshot must use rate 1 and equal amounts.")
            elif (source.exchange_rate_id is None or source.fx_rounding_mode not in
                  ("ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN")):
                raise ObligationError("Foreign-currency invoice requires an approved rate reference and rounding policy.")

    def create_from_invoice(self, source: InvoiceObligationSource, *, connection=None) -> UUID:
        self.validate(source)
        direction = self.ALLOWED_MODULES[source.source_module]
        item = Obligation(
            ledger_id=source.ledger_id, party_id=source.party_id, direction=direction,
            document_type="invoice",
            description=(source.description or f"Invoice {source.invoice_number}").strip(),
            issue_date=source.issue_date, currency=source.currency.strip().upper(),
            amount_minor=source.total_minor, due_date=source.due_date,
            document_id=source.source_id, document_number=source.invoice_number.strip(),
            source_module=source.source_module, base_currency=source.base_currency,
            amount_base_minor=source.base_total_minor,
            currency_minor_unit_digits=source.currency_minor_unit_digits,
            base_currency_minor_unit_digits=source.base_currency_minor_unit_digits,
            exchange_rate_id=source.exchange_rate_id, exchange_rate=source.exchange_rate,
            fx_rounding_mode=source.fx_rounding_mode,
        )
        return self._obligations.create(item, connection=connection)
