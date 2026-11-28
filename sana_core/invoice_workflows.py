"""Atomic sales/purchase invoice posting into trade and accounting ledgers.

All writes (invoice, immutable line snapshots, obligation and journal) use the
caller's CoreDatabase transaction connection. This module never commits/closes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_HALF_EVEN, ROUND_DOWN
from typing import Optional, Sequence
from uuid import UUID

from sana_accounting.invoice_adapter import InvoiceObligationAdapter, InvoiceObligationSource
from sana_accounting.currency import CurrencyAmountError, convert_minor_units
from sana_accounting.posting import JournalLine, JournalPostingService
from sana_accounting.invoice_journal_builder import (
    InvoiceAmounts, InvoiceJournalBuilder, InvoiceJournalBuildError,
)
from .context import BusinessContext


class InvoiceWorkflowError(ValueError):
    """Invoice validation or posting failed."""


@dataclass(frozen=True)
class InvoiceLineInput:
    product_id: UUID
    description: str
    quantity: Decimal | str | int
    unit_code: str
    unit_price_minor: int
    line_discount_minor: int = 0
    variant_id: Optional[UUID] = None


@dataclass(frozen=True)
class PostedInvoice:
    invoice_id: UUID
    obligation_id: UUID
    journal_id: UUID
    invoice_number: str
    total_minor: int
    currency: str
    source_module: str


def _minor(value: int, field: str, *, allow_zero: bool = True) -> int:
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise InvoiceWorkflowError(f"{field} must be a valid integer minor-unit amount.")
    return value


def _validate_counterparty_journal(source_module: str, party_id: UUID,
                                 currency: str, total_minor: int,
                                 base_total_minor: int, exchange_rate: str,
                                 journal_lines: Sequence[JournalLine]) -> None:
    if any(not isinstance(line.currency, str) or line.currency.strip().upper() != currency
           for line in journal_lines):
        raise InvoiceWorkflowError("Every invoice journal line must use the invoice transaction currency.")
    expected_rate = Decimal(exchange_rate)
    for line in journal_lines:
        try:
            line_rate = Decimal(str(line.exchange_rate))
        except (InvalidOperation, ValueError, TypeError):
            raise InvoiceWorkflowError("Every invoice journal line must carry a valid FX rate.") from None
        if not line_rate.is_finite() or line_rate <= 0 or line_rate != expected_rate:
            raise InvoiceWorkflowError("Every invoice journal line must use the approved invoice FX rate snapshot.")
    party_lines = [line for line in journal_lines
                   if line.party_id == party_id and line.currency.upper() == currency]
    party_debit = sum(line.debit_minor for line in party_lines)
    party_credit = sum(line.credit_minor for line in party_lines)
    party_base_debit = sum(line.base_debit_minor for line in party_lines)
    party_base_credit = sum(line.base_credit_minor for line in party_lines)
    if source_module == "sales":
        if (party_debit != total_minor or party_credit != 0
                or party_base_debit != base_total_minor or party_base_credit != 0):
            raise InvoiceWorkflowError("Sales journal must debit customer receivable for exact transaction and base totals.")
    elif (party_credit != total_minor or party_debit != 0
          or party_base_credit != base_total_minor or party_base_debit != 0):
        raise InvoiceWorkflowError("Purchase journal must credit supplier payable for exact transaction and base totals.")


def _normalize_lines(lines: Sequence[InvoiceLineInput]):
    if not lines:
        raise InvoiceWorkflowError("An invoice must contain at least one line.")
    normalized = []
    gross_total = 0
    discount_total = 0
    for index, line in enumerate(lines, start=1):
        try:
            quantity = Decimal(str(line.quantity))
        except (InvalidOperation, ValueError):
            raise InvoiceWorkflowError(f"Line {index}: invalid quantity.") from None
        if not quantity.is_finite() or quantity <= 0 or quantity.as_tuple().exponent < -3:
            raise InvoiceWorkflowError(f"Line {index}: quantity must be positive with at most three decimals.")
        price = _minor(line.unit_price_minor, f"Line {index} unit price")
        discount = _minor(line.line_discount_minor, f"Line {index} discount")
        unit = line.unit_code.strip() if isinstance(line.unit_code, str) else ""
        description = line.description.strip() if isinstance(line.description, str) else ""
        if not unit or len(unit) > 16 or not description:
            raise InvoiceWorkflowError(f"Line {index}: description and unit are required.")
        gross = int((quantity * price).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if discount > gross:
            raise InvoiceWorkflowError(f"Line {index}: discount exceeds the gross line amount.")
        net = gross - discount
        gross_total += gross
        discount_total += discount
        normalized.append((line, quantity, gross, discount, net, description, unit))
    return normalized, gross_total, discount_total


class InvoicePostingService:
    MODULES = {
        "sales": {
            "header": "sana_sales_invoice", "line": "sana_sales_invoice_line",
            "party_column": "customer_party_id", "price_column": "unit_price_minor",
            "direction": "receivable",
        },
        "purchases": {
            "header": "sana_purchase_invoice", "line": "sana_purchase_invoice_line",
            "party_column": "supplier_party_id", "price_column": "unit_cost_minor",
            "direction": "payable",
        },
    }

    def __init__(self, obligation_adapter: InvoiceObligationAdapter,
                 journal_service: JournalPostingService,
                 journal_builder: Optional[InvoiceJournalBuilder] = None):
        self._obligations = obligation_adapter
        self._journals = journal_service
        self._journal_builder = journal_builder

    def create_and_post(self, connection, context: BusinessContext, *,
                        source_module: str, ledger_id: UUID, counterparty_party_id: UUID,
                        invoice_number: str, issue_date: date, currency: str,
                        subtotal_minor: int, discount_minor: int, tax_minor: int,
                        total_minor: int, lines: Sequence[InvoiceLineInput],
                        fiscal_period_id: UUID, journal_no: int,
                        journal_lines: Optional[Sequence[JournalLine]] = None,
                        idempotency_key: str,
                        purchase_cost_mapping: Optional[str] = None,
                        due_date: Optional[date] = None, notes: Optional[str] = None,
                        created_by: Optional[UUID] = None,
                        exchange_rate_id: Optional[UUID] = None,
                        fx_rounding_mode: Optional[str] = None) -> PostedInvoice:
        config = self.MODULES.get(source_module)
        if config is None:
            raise InvoiceWorkflowError("Source module must be sales or purchases.")
        number = invoice_number.strip() if isinstance(invoice_number, str) else ""
        currency_code = currency.strip().upper() if isinstance(currency, str) else ""
        if not number or len(number) > 100 or len(currency_code) != 3:
            raise InvoiceWorkflowError("A valid invoice number and three-letter currency are required.")
        if not isinstance(issue_date, date) or (due_date is not None and due_date < issue_date):
            raise InvoiceWorkflowError("Invoice dates are invalid.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise InvoiceWorkflowError("A stable idempotency key is required.")
        subtotal = _minor(subtotal_minor, "Subtotal", allow_zero=False)
        discount = _minor(discount_minor, "Discount")
        tax = _minor(tax_minor, "Tax")
        total = _minor(total_minor, "Total", allow_zero=False)
        normalized, gross_sum, line_discounts = _normalize_lines(lines)
        if gross_sum != subtotal:
            raise InvoiceWorkflowError("Invoice subtotal must equal the sum of gross line amounts.")
        if discount + line_discounts > subtotal:
            raise InvoiceWorkflowError("Combined invoice and line discounts exceed subtotal.")
        if total != subtotal - discount - line_discounts + tax:
            raise InvoiceWorkflowError("Invoice total does not reconcile to subtotal, discounts and tax.")
        if journal_lines is not None and len(journal_lines) < 2:
            raise InvoiceWorkflowError("A balanced accounting journal is required to post an invoice.")
        if journal_lines is None and self._journal_builder is None:
            raise InvoiceWorkflowError("Provide journal lines or configure an invoice journal builder.")

        scope = str(context.business_instance_id)
        cur = connection.cursor()
        try:
            cur.execute(
                "SELECT business_instance_id,status,base_currency FROM sana_ledger WHERE id=%s FOR UPDATE",
                (str(ledger_id),),
            )
            ledger = cur.fetchone()
            if ledger is None or str(ledger[0]) != scope or ledger[1] != "open":
                raise InvoiceWorkflowError("An open ledger in the current business instance is required.")

            # Resolve the currency metadata and FX rate from this business's approved configuration.
            cur.execute(
                """SELECT bi.base_currency,l.base_currency,ic.minor_unit_digits,
                          bc.minor_unit_digits,bcur.is_enabled,ic.is_active,bc.is_active
                     FROM sana_business_instance bi
                     JOIN sana_ledger l ON l.business_instance_id=bi.id
                     JOIN sana_currency ic ON ic.code=%s
                     JOIN sana_currency bc ON bc.code=l.base_currency
                     LEFT JOIN sana_business_currency bcur
                       ON bcur.business_instance_id=bi.id AND bcur.currency_code=ic.code
                    WHERE bi.id=%s AND l.id=%s""",
                (currency_code, scope, str(ledger_id)),
            )
            currency_config = cur.fetchone()
            if currency_config is None:
                raise InvoiceWorkflowError("Invoice currency or ledger base currency is not configured.")
            business_base, ledger_base, currency_digits, base_digits, enabled, currency_active, base_active = currency_config
            base_code = str(ledger_base).strip().upper()
            if str(business_base).strip().upper() != base_code:
                raise InvoiceWorkflowError("Business base currency and ledger base currency must match.")
            if not enabled or not currency_active or not base_active:
                raise InvoiceWorkflowError("Invoice currency must be active and enabled for this business.")

            transaction_amounts = InvoiceAmounts(
                subtotal_minor=subtotal, line_discount_minor=line_discounts,
                invoice_discount_minor=discount, tax_minor=tax, total_minor=total,
            )
            if currency_code == base_code:
                if exchange_rate_id is not None or fx_rounding_mode is not None:
                    raise InvoiceWorkflowError("Base-currency invoice must use rate 1 without an FX reference.")
                rate_value = Decimal("1")
                base_amounts = transaction_amounts
                fx_rate_id = None
                rounding_name = None
            else:
                rounding_modes = {
                    "ROUND_HALF_UP": ROUND_HALF_UP,
                    "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
                    "ROUND_DOWN": ROUND_DOWN,
                }
                if exchange_rate_id is None or fx_rounding_mode not in rounding_modes:
                    raise InvoiceWorkflowError(
                        "Foreign-currency invoice requires an approved exchange-rate ID and explicit rounding policy."
                    )
                cur.execute(
                    """SELECT rate FROM sana_exchange_rate
                        WHERE id=%s AND business_instance_id=%s
                          AND base_currency=%s AND quote_currency=%s
                          AND status='approved'
                          AND effective_at < (%s + INTERVAL '1 day')
                        FOR SHARE""",
                    (str(exchange_rate_id), scope, currency_code, base_code, issue_date),
                )
                rate_row = cur.fetchone()
                if rate_row is None:
                    raise InvoiceWorkflowError("No approved exchange rate is valid for this invoice date and currency pair.")
                rate_value = Decimal(str(rate_row[0]))
                fx_rate_id = exchange_rate_id
                rounding_name = fx_rounding_mode
                try:
                    base_subtotal = convert_minor_units(
                        subtotal, currency_digits, base_digits, rate_value,
                        rounding=rounding_modes[fx_rounding_mode],
                    )
                    base_line_discount = convert_minor_units(
                        line_discounts, currency_digits, base_digits, rate_value,
                        rounding=rounding_modes[fx_rounding_mode],
                    )
                    base_invoice_discount = convert_minor_units(
                        discount, currency_digits, base_digits, rate_value,
                        rounding=rounding_modes[fx_rounding_mode],
                    )
                    base_tax = convert_minor_units(
                        tax, currency_digits, base_digits, rate_value,
                        rounding=rounding_modes[fx_rounding_mode],
                    )
                except CurrencyAmountError as exc:
                    raise InvoiceWorkflowError(str(exc)) from exc
                base_total = base_subtotal - base_line_discount - base_invoice_discount + base_tax
                if base_total <= 0:
                    raise InvoiceWorkflowError("Converted invoice total must be positive.")
                base_amounts = InvoiceAmounts(
                    subtotal_minor=base_subtotal,
                    line_discount_minor=base_line_discount,
                    invoice_discount_minor=base_invoice_discount,
                    tax_minor=base_tax, total_minor=base_total,
                )

            rate_text = str(rate_value)
            if journal_lines is None:
                try:
                    journal_lines = self._journal_builder.build(
                        connection=connection, ledger_id=ledger_id,
                        counterparty_party_id=counterparty_party_id,
                        currency=currency_code, base_currency=base_code,
                        source_module=source_module, amounts=transaction_amounts,
                        base_amounts=None if currency_code == base_code else base_amounts,
                        exchange_rate=rate_text,
                        purchase_cost_mapping=purchase_cost_mapping,
                    )
                except InvoiceJournalBuildError as exc:
                    raise InvoiceWorkflowError(str(exc)) from exc
            _validate_counterparty_journal(
                source_module, counterparty_party_id, currency_code, total,
                base_amounts.total_minor, rate_text, journal_lines,
            )

            # Idempotent replay: verify the existing posted invoice and return its linked accounting records.
            cur.execute(
                f"""SELECT id,invoice_number,{config['party_column']},issue_date,due_date,
                           currency,subtotal_minor,discount_minor,tax_minor,total_minor,status,
                           base_currency,currency_minor_unit_digits,base_currency_minor_unit_digits,
                           exchange_rate_id,exchange_rate,fx_rounding_mode,
                           base_subtotal_minor,base_discount_minor,base_tax_minor,base_total_minor
                    FROM {config['header']}
                    WHERE business_instance_id=%s AND invoice_number=%s FOR UPDATE""",
                (scope, number),
            )
            existing = cur.fetchone()
            if existing:
                expected = (number, str(counterparty_party_id), issue_date, due_date,
                            currency_code, subtotal, discount, tax, total, "posted")
                actual = (existing[1], str(existing[2]), existing[3], existing[4],
                          str(existing[5]).strip().upper(), int(existing[6]), int(existing[7]),
                          int(existing[8]), int(existing[9]), existing[10])
                if actual != expected:
                    raise InvoiceWorkflowError("Invoice number already exists with a different snapshot.")
                expected_fx = (
                    base_code, int(currency_digits), int(base_digits),
                    str(fx_rate_id) if fx_rate_id else None, rate_value, rounding_name,
                    base_amounts.subtotal_minor,
                    base_amounts.line_discount_minor + base_amounts.invoice_discount_minor,
                    base_amounts.tax_minor, base_amounts.total_minor,
                )
                actual_fx = (
                    str(existing[11]).strip().upper() if existing[11] else None,
                    int(existing[12]) if existing[12] is not None else None,
                    int(existing[13]) if existing[13] is not None else None,
                    str(existing[14]) if existing[14] else None,
                    Decimal(str(existing[15])) if existing[15] is not None else None,
                    existing[16],
                    int(existing[17]) if existing[17] is not None else None,
                    int(existing[18]) if existing[18] is not None else None,
                    int(existing[19]) if existing[19] is not None else None,
                    int(existing[20]) if existing[20] is not None else None,
                )
                if actual_fx != expected_fx:
                    raise InvoiceWorkflowError("Invoice number already exists with a different FX snapshot.")
                invoice_id = UUID(str(existing[0]))
                cur.execute(
                    f"""SELECT product_id,variant_id,description_snapshot,quantity,unit_code,
                               {config['price_column']},discount_minor,line_total_minor
                        FROM {config['line']}
                        WHERE business_instance_id=%s AND invoice_id=%s ORDER BY line_no""",
                    (scope, str(invoice_id)),
                )
                stored_lines = cur.fetchall()
                expected_lines = [
                    (str(line.product_id), str(line.variant_id) if line.variant_id else None,
                     description, quantity, unit, line.unit_price_minor, line_discount, net)
                    for line, quantity, gross, line_discount, net, description, unit in normalized
                ]
                actual_lines = [
                    (str(row[0]), str(row[1]) if row[1] else None, row[2],
                     Decimal(str(row[3])), row[4], int(row[5]), int(row[6]), int(row[7]))
                    for row in stored_lines
                ]
                if actual_lines != expected_lines:
                    raise InvoiceWorkflowError("Invoice number already exists with different line snapshots.")
                obligation = self._obligations.create_from_invoice(
                    InvoiceObligationSource(
                        ledger_id=ledger_id, party_id=counterparty_party_id,
                        source_module=source_module, source_id=invoice_id,
                        invoice_number=number, status="posted", issue_date=issue_date,
                        currency=currency_code, total_minor=total, due_date=due_date,
                        description=f"{'Sales' if source_module == 'sales' else 'Purchase'} invoice {number}",
                    base_currency=base_code, base_total_minor=base_amounts.total_minor,
                        currency_minor_unit_digits=int(currency_digits),
                        base_currency_minor_unit_digits=int(base_digits),
                        exchange_rate_id=fx_rate_id, exchange_rate=rate_text,
                        fx_rounding_mode=rounding_name,
                ),
                    connection=connection,
                )
                journal = self._journals.post(
                    ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                    journal_no=journal_no, journal_date=issue_date,
                    source_module=source_module, source_type="invoice", source_id=invoice_id,
                    description=f"{'Sales' if source_module == 'sales' else 'Purchase'} invoice {number}",
                    lines=journal_lines, idempotency_key=idempotency_key,
                    created_by=created_by, connection=connection,
                )
                return PostedInvoice(invoice_id, obligation, journal, number, total,
                                     currency_code, source_module)

            cur.execute(
                f"""INSERT INTO {config['header']}
                    (business_instance_id,ledger_id,{config['party_column']},invoice_number,
                     status,issue_date,due_date,currency,subtotal_minor,discount_minor,
                     tax_minor,total_minor,notes,created_by,base_currency,
                     currency_minor_unit_digits,base_currency_minor_unit_digits,
                     exchange_rate_id,exchange_rate,fx_rounding_mode,
                     base_subtotal_minor,base_discount_minor,base_tax_minor,base_total_minor)
                    VALUES (%s,%s,%s,%s,'draft',%s,%s,%s,%s,%s,%s,%s,%s,%s,
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    RETURNING id""",
                (scope, str(ledger_id), str(counterparty_party_id), number, issue_date,
                 due_date, currency_code, subtotal, discount, tax, total, notes,
                 str(created_by) if created_by else None, base_code,
                 int(currency_digits), int(base_digits),
                 str(fx_rate_id) if fx_rate_id else None, rate_value, rounding_name,
                 base_amounts.subtotal_minor,
                 base_amounts.line_discount_minor + base_amounts.invoice_discount_minor,
                 base_amounts.tax_minor, base_amounts.total_minor),
            )
            invoice_id = UUID(str(cur.fetchone()[0]))

            for line_no, (line, quantity, gross, line_discount, net, description, unit) in enumerate(normalized, 1):
                cur.execute(
                    f"""INSERT INTO {config['line']}
                        (business_instance_id,invoice_id,line_no,product_id,variant_id,
                         description_snapshot,quantity,unit_code,{config['price_column']},
                         discount_minor,line_total_minor)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (scope, str(invoice_id), line_no, str(line.product_id),
                     str(line.variant_id) if line.variant_id else None, description,
                     quantity, unit, line.unit_price_minor, line_discount, net),
                )

            cur.execute(
                f"""UPDATE {config['header']} SET status='posted',posted_at=now()
                    WHERE business_instance_id=%s AND id=%s AND status='draft'""",
                (scope, str(invoice_id)),
            )
            if cur.rowcount != 1:
                raise InvoiceWorkflowError("Invoice could not transition to posted.")

            obligation = self._obligations.create_from_invoice(
                InvoiceObligationSource(
                    ledger_id=ledger_id, party_id=counterparty_party_id,
                    source_module=source_module, source_id=invoice_id,
                    invoice_number=number, status="posted", issue_date=issue_date,
                    currency=currency_code, total_minor=total, due_date=due_date,
                    description=f"{'Sales' if source_module == 'sales' else 'Purchase'} invoice {number}",
                base_currency=base_code, base_total_minor=base_amounts.total_minor,
                        currency_minor_unit_digits=int(currency_digits),
                        base_currency_minor_unit_digits=int(base_digits),
                        exchange_rate_id=fx_rate_id, exchange_rate=rate_text,
                        fx_rounding_mode=rounding_name,
            ),
                connection=connection,
            )
            journal = self._journals.post(
                ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                journal_no=journal_no, journal_date=issue_date,
                source_module=source_module, source_type="invoice", source_id=invoice_id,
                description=f"{'Sales' if source_module == 'sales' else 'Purchase'} invoice {number}",
                lines=journal_lines, idempotency_key=idempotency_key,
                created_by=created_by, connection=connection,
            )
            return PostedInvoice(invoice_id, obligation, journal, number, total,
                                 currency_code, source_module)
        finally:
            cur.close()
