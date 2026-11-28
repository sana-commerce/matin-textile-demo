"""Configurable double-entry builders for sales and purchase invoices.

Transaction-currency amounts and ledger-base-currency snapshots are posted
side-by-side. Foreign-currency callers must provide converted component totals
and the exact approved rate snapshot; this builder never fetches or invents FX.
"""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Optional
from uuid import UUID

from sana_accounting.account_mappings import LedgerAccountMappingService, AccountMappingError
from sana_accounting.posting import JournalLine


class InvoiceJournalBuildError(ValueError):
    """Invoice totals cannot be represented by the configured ledger mappings."""


@dataclass(frozen=True)
class InvoiceAmounts:
    subtotal_minor: int
    line_discount_minor: int
    invoice_discount_minor: int
    tax_minor: int
    total_minor: int


class InvoiceJournalBuilder:
    def __init__(self, mappings: LedgerAccountMappingService):
        self._mappings = mappings

    @staticmethod
    def _validate(amounts: InvoiceAmounts, field: str) -> None:
        values = (amounts.subtotal_minor, amounts.line_discount_minor,
                  amounts.invoice_discount_minor, amounts.tax_minor,
                  amounts.total_minor)
        if any(type(v) is not int or v < 0 for v in values):
            raise InvoiceJournalBuildError(f"{field} must be non-negative integer minor units.")
        discounts = amounts.line_discount_minor + amounts.invoice_discount_minor
        if amounts.subtotal_minor <= 0 or discounts > amounts.subtotal_minor:
            raise InvoiceJournalBuildError(f"{field} discounts cannot exceed a positive subtotal.")
        if amounts.total_minor != amounts.subtotal_minor - discounts + amounts.tax_minor:
            raise InvoiceJournalBuildError(f"{field} total does not reconcile to subtotal, discounts and tax.")

    @staticmethod
    def _line(account_id: UUID, currency: str, amount: int, base_amount: int,
              side: str, *, exchange_rate: str, party_id: Optional[UUID] = None,
              memo: str) -> Optional[JournalLine]:
        if amount == 0 and base_amount == 0:
            return None
        if amount == 0 or base_amount == 0:
            raise InvoiceJournalBuildError("Transaction and base currency line amounts must both be non-zero.")
        return JournalLine(
            account_id=account_id, currency=currency,
            debit_minor=amount if side == "debit" else 0,
            credit_minor=amount if side == "credit" else 0,
            base_debit_minor=base_amount if side == "debit" else 0,
            base_credit_minor=base_amount if side == "credit" else 0,
            exchange_rate=exchange_rate,
            party_id=party_id, memo=memo,
        )

    def build(self, *, connection, ledger_id: UUID, counterparty_party_id: UUID,
              currency: str, base_currency: str, source_module: str,
              amounts: InvoiceAmounts, base_amounts: Optional[InvoiceAmounts] = None,
              exchange_rate: str = "1",
              purchase_cost_mapping: Optional[str] = None) -> tuple[JournalLine, ...]:
        self._validate(amounts, "Invoice amounts")
        currency_code = currency.strip().upper()
        base_code = base_currency.strip().upper()
        if len(currency_code) != 3 or len(base_code) != 3:
            raise InvoiceJournalBuildError("Invoice and ledger base currencies must be three-letter codes.")
        if currency_code == base_code:
            if base_amounts is not None or Decimal(str(exchange_rate)) != Decimal("1"):
                raise InvoiceJournalBuildError("Base-currency invoices must use identical amounts and rate 1.")
            base = amounts
        else:
            if base_amounts is None:
                raise InvoiceJournalBuildError(
                    "Foreign-currency invoice requires explicit converted base-currency amount snapshots."
                )
            self._validate(base_amounts, "Base-currency invoice amounts")
            try:
                rate = Decimal(str(exchange_rate))
            except (InvalidOperation, ValueError):
                raise InvoiceJournalBuildError("A valid approved exchange rate is required.") from None
            if not rate.is_finite() or rate <= 0:
                raise InvoiceJournalBuildError("A valid approved exchange rate is required.")
            base = base_amounts
        if source_module not in ("sales", "purchases"):
            raise InvoiceJournalBuildError("Source module must be sales or purchases.")

        discount = amounts.line_discount_minor + amounts.invoice_discount_minor
        base_discount = base.line_discount_minor + base.invoice_discount_minor
        required = ["accounts_receivable", "sales_revenue"]
        if source_module == "purchases":
            if purchase_cost_mapping not in ("purchase_expense", "inventory_asset"):
                raise InvoiceJournalBuildError(
                    "Purchase cost treatment must explicitly be purchase_expense or inventory_asset."
                )
            required = ["accounts_payable", purchase_cost_mapping]
        if discount:
            required.append("sales_discount" if source_module == "sales" else "purchase_discount")
        if amounts.tax_minor:
            required.append("output_tax_payable" if source_module == "sales" else "input_tax_receivable")
        try:
            accounts = self._mappings.get_required_mappings(
                ledger_id=ledger_id, mapping_codes=required, connection=connection
            )
        except AccountMappingError as exc:
            raise InvoiceJournalBuildError(str(exc)) from exc

        lines = []
        rate_text = str(Decimal(str(exchange_rate)))
        if source_module == "sales":
            candidates = [
                self._line(accounts["accounts_receivable"], currency_code, amounts.total_minor,
                           base.total_minor, "debit", exchange_rate=rate_text,
                           party_id=counterparty_party_id, memo="Customer receivable"),
                self._line(accounts["sales_revenue"], currency_code, amounts.subtotal_minor,
                           base.subtotal_minor, "credit", exchange_rate=rate_text,
                           memo="Gross sales revenue before discounts"),
                self._line(accounts["sales_discount"], currency_code, discount,
                           base_discount, "debit", exchange_rate=rate_text,
                           memo="Sales discounts") if discount else None,
                self._line(accounts["output_tax_payable"], currency_code, amounts.tax_minor,
                           base.tax_minor, "credit", exchange_rate=rate_text,
                           memo="Output tax payable") if amounts.tax_minor else None,
            ]
        else:
            candidates = [
                self._line(accounts[purchase_cost_mapping], currency_code, amounts.subtotal_minor,
                           base.subtotal_minor, "debit", exchange_rate=rate_text,
                           memo="Purchase cost / inventory recognition"),
                self._line(accounts["purchase_discount"], currency_code, discount,
                           base_discount, "credit", exchange_rate=rate_text,
                           memo="Purchase discounts") if discount else None,
                self._line(accounts["input_tax_receivable"], currency_code, amounts.tax_minor,
                           base.tax_minor, "debit", exchange_rate=rate_text,
                           memo="Input tax receivable") if amounts.tax_minor else None,
                self._line(accounts["accounts_payable"], currency_code, amounts.total_minor,
                           base.total_minor, "credit", exchange_rate=rate_text,
                           party_id=counterparty_party_id, memo="Supplier payable"),
            ]
        lines.extend(line for line in candidates if line is not None)
        debit = sum(line.base_debit_minor for line in lines)
        credit = sum(line.base_credit_minor for line in lines)
        if debit != credit:
            raise InvoiceJournalBuildError("Generated invoice journal is not balanced in ledger base currency.")
        return tuple(lines)
