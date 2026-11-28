"""Customer advance receipt, immutable application and balance subledger.

Receipts post to the ledger-scoped liability mapping; base-currency applications
release that liability against customer receivables without a cash movement.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional
from uuid import UUID, uuid4

from .account_mappings import LedgerAccountMappingService
from .cash import CashTransaction, CashTransactionService
from .posting import JournalLine, JournalPostingService
from .currency import convert_minor_units, CurrencyAmountError


class CustomerAdvanceError(ValueError):
    """Customer advance receipt validation or persistence failed."""


@dataclass(frozen=True)
class CustomerAdvanceReceipt:
    ledger_id: UUID
    party_id: UUID
    financial_account_id: UUID
    fiscal_period_id: UUID
    amount_minor: int
    base_amount_minor: int
    currency: str
    effective_date: date
    idempotency_key: str
    description: str
    created_by: Optional[UUID] = None
    memo: Optional[str] = None
    exchange_rate: Optional[str] = None
    exchange_rate_id: Optional[UUID] = None
    rounding_mode: str = "ROUND_HALF_UP"


class CustomerAdvanceService:
    """Record and apply customer funds while preserving immutable party detail."""

    def __init__(self, connection_factory: Callable[[], object],
                 cash: CashTransactionService,
                 mappings: LedgerAccountMappingService,
                 journals: Optional[JournalPostingService] = None):
        self._connection_factory = connection_factory
        self._cash = cash
        self._mappings = mappings
        self._journals = journals

    def receive(self, item: CustomerAdvanceReceipt, *, connection=None) -> tuple[UUID, UUID]:
        if type(item.amount_minor) is not int or item.amount_minor <= 0:
            raise CustomerAdvanceError("Advance amount must be a positive integer.")
        if type(item.base_amount_minor) is not int or item.base_amount_minor <= 0:
            raise CustomerAdvanceError("Base-currency amount must be a positive integer.")
        if len(item.currency) != 3 or not item.description.strip():
            raise CustomerAdvanceError("Currency and receipt description are required.")
        if item.rounding_mode not in ("ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN"):
            raise CustomerAdvanceError("A supported FX rounding mode is required.")
        if not item.idempotency_key or len(item.idempotency_key) > 112:
            raise CustomerAdvanceError("A stable idempotency key is required.")

        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(item.fiscal_period_id),str(item.ledger_id)))
            period = cur.fetchone()
            if period is None or period[0] != "open":
                raise CustomerAdvanceError("An open fiscal period in this ledger is required.")
            if not (period[1] <= item.effective_date <= period[2]):
                raise CustomerAdvanceError("Receipt date is outside the selected fiscal period.")
            cur.execute("SELECT status,base_currency,business_instance_id FROM sana_ledger WHERE id=%s FOR UPDATE",
                        (str(item.ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise CustomerAdvanceError("An open ledger is required.")
            business_id = str(ledger[2])
            base_currency = str(ledger[1]).strip().upper()
            currency = item.currency.strip().upper()
            if currency == base_currency:
                if item.exchange_rate_id is not None:
                    raise CustomerAdvanceError("Base-currency advance must not reference an FX rate.")
                rate = Decimal("1")
                rate_id = None
                if item.base_amount_minor != item.amount_minor:
                    raise CustomerAdvanceError("Base-currency advance must have a 1:1 carrying amount.")
                currency_digits = base_digits = None
            else:
                if item.exchange_rate_id is None:
                    raise CustomerAdvanceError("Foreign-currency advance requires an approved exchange-rate ID.")
                cur.execute("""SELECT fc.minor_unit_digits,bc.minor_unit_digits,bcurr.is_enabled,er.rate
                               FROM sana_currency fc
                               JOIN sana_currency bc ON bc.code=%s AND bc.is_active=true
                               LEFT JOIN sana_business_currency bcurr
                                 ON bcurr.business_instance_id=%s AND bcurr.currency_code=fc.code
                               LEFT JOIN sana_exchange_rate er
                                 ON er.id=%s AND er.business_instance_id=%s
                                AND er.base_currency=fc.code AND er.quote_currency=bc.code
                                AND er.status='approved'
                                AND er.effective_at < (%s + INTERVAL '1 day')
                               WHERE fc.code=%s AND fc.is_active=true""",
                            (base_currency,business_id,str(item.exchange_rate_id),business_id,
                             item.effective_date,currency))
                fx_row = cur.fetchone()
                if fx_row is None or not fx_row[2] or fx_row[3] is None:
                    raise CustomerAdvanceError("Foreign-currency advance requires an approved, effective rate for enabled currencies.")
                currency_digits,base_digits = int(fx_row[0]),int(fx_row[1])
                rate = Decimal(str(fx_row[3]))
                rate_id = item.exchange_rate_id
                if item.exchange_rate is not None:
                    try:
                        supplied_rate = Decimal(str(item.exchange_rate))
                    except (InvalidOperation, ValueError, TypeError) as exc:
                        raise CustomerAdvanceError("Supplied exchange rate is invalid.") from exc
                    if not supplied_rate.is_finite() or supplied_rate != rate:
                        raise CustomerAdvanceError("Supplied exchange rate differs from the approved rate ID.")
                try:
                    expected_base = convert_minor_units(
                        item.amount_minor,currency_digits,base_digits,rate,
                        rounding=item.rounding_mode)
                except CurrencyAmountError as exc:
                    raise CustomerAdvanceError(f"Advance FX conversion failed: {exc}") from exc
                if expected_base != item.base_amount_minor:
                    raise CustomerAdvanceError("Advance base amount does not match its approved FX rate and rounding policy.")

            cur.execute("""SELECT business_instance_id,is_active FROM sana_party
                           WHERE id=%s FOR UPDATE""", (str(item.party_id),))
            party = cur.fetchone()
            if party is None or not party[1] or str(party[0]) != business_id:
                raise CustomerAdvanceError("An active customer party in this business instance is required.")

            cur.execute("""SELECT id,cash_transaction_id,receipt_journal_id,party_id,
                                  amount_minor,currency,effective_date,exchange_rate_id,
                                  exchange_rate,rounding_mode
                           FROM sana_customer_advance
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(item.ledger_id), item.idempotency_key))
            prior = cur.fetchone()
            if prior:
                same = (str(prior[3]) == str(item.party_id)
                        and int(prior[4]) == item.amount_minor
                        and str(prior[5]).strip().upper() == currency
                        and prior[6] == item.effective_date
                        and (str(prior[7]) if prior[7] else None) == (str(rate_id) if rate_id else None)
                        and Decimal(str(prior[8] or 1)) == rate
                        and (prior[9] or "ROUND_HALF_UP") == item.rounding_mode)
                if not same:
                    raise CustomerAdvanceError("Idempotency key was used for a different customer advance.")
                if owns:
                    conn.commit()
                return UUID(str(prior[0])), UUID(str(prior[1]))

            advance_account = self._mappings.get_mapping(
                ledger_id=item.ledger_id, mapping_code="customer_advances", connection=conn)
            cash_item = CashTransaction(
                ledger_id=item.ledger_id,
                financial_account_id=item.financial_account_id,
                counter_account_id=advance_account,
                fiscal_period_id=item.fiscal_period_id,
                direction="I",
                amount_minor=item.amount_minor,
                base_amount_minor=item.base_amount_minor,
                currency=currency,
                effective_date=item.effective_date,
                description=item.description,
                idempotency_key="advance:" + item.idempotency_key,
                source_module="accounting",
                source_type="customer_advance_receipt",
                counterparty_party_id=item.party_id,
                created_by=item.created_by,
                memo=item.memo,
                exchange_rate=format(rate, ".12f"),
            )
            cash_id, journal_id = self._cash.record(cash_item, connection=conn)
            cur.execute("""INSERT INTO sana_customer_advance
                (ledger_id,party_id,cash_transaction_id,receipt_journal_id,currency,
                 amount_minor,base_currency,amount_base_minor,
                 effective_date,idempotency_key,created_by,exchange_rate_id,
                 exchange_rate,rounding_mode,currency_minor_unit_digits,base_currency_minor_unit_digits,
                 open_base_carrying_minor)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id""",
                (str(item.ledger_id),str(item.party_id),str(cash_id),str(journal_id),
                 item.currency.upper(),item.amount_minor,
                 base_currency,item.base_amount_minor,item.effective_date,
                 item.idempotency_key,str(item.created_by) if item.created_by else None,
                 str(rate_id) if rate_id else None,format(rate,".12f"),item.rounding_mode,
                 currency_digits,base_digits,item.base_amount_minor))
            row = cur.fetchone()
            if row is None:
                raise CustomerAdvanceError("Customer advance subledger record could not be created.")
            if owns:
                conn.commit()
            return UUID(str(row[0])), cash_id
        except Exception:
            if owns:
                conn.rollback()
            raise
        finally:
            if owns:
                conn.close()


    def apply_to_obligation(self, *, ledger_id: UUID, advance_id: UUID,
                            obligation_id: UUID, amount_minor: int,
                            fiscal_period_id: UUID, effective_date: date,
                            journal_no: int, idempotency_key: str,
                            created_by: Optional[UUID] = None,
                            connection=None) -> tuple[UUID, UUID]:
        """Apply a base-currency advance to an open receivable without cash movement."""
        if self._journals is None:
            raise CustomerAdvanceError("A journal posting service is required.")
        if type(amount_minor) is not int or amount_minor <= 0:
            raise CustomerAdvanceError("Application amount must be a positive integer.")
        if not idempotency_key or len(idempotency_key) > 106:
            raise CustomerAdvanceError("Application idempotency key must be 1–106 characters.")
        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Match JournalPostingService lock order: fiscal period, then ledger.
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(fiscal_period_id),str(ledger_id)))
            period = cur.fetchone()
            if period is None or period[0] != "open":
                raise CustomerAdvanceError("An open fiscal period in this ledger is required.")
            if not (period[1] <= effective_date <= period[2]):
                raise CustomerAdvanceError("Application date is outside the selected fiscal period.")
            cur.execute("SELECT status,base_currency FROM sana_ledger WHERE id=%s FOR UPDATE",
                        (str(ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise CustomerAdvanceError("An open ledger is required.")
            base = str(ledger[1]).strip().upper()
            cur.execute("""SELECT id,party_id,currency,amount_minor,base_currency
                           FROM sana_customer_advance WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(advance_id), str(ledger_id)))
            advance = cur.fetchone()
            if advance is None:
                raise CustomerAdvanceError("Advance receipt was not found in this ledger.")
            party_id, currency = UUID(str(advance[1])), str(advance[2]).strip().upper()
            if currency != base or str(advance[4]).strip().upper() != base:
                raise CustomerAdvanceError("Foreign-currency advance applications require the FX workflow.")
            cur.execute("""SELECT party_id,direction,currency,amount_minor,settled_minor,status,
                                  base_currency,open_base_carrying_minor
                           FROM sana_obligation WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(obligation_id), str(ledger_id)))
            obligation = cur.fetchone()
            if obligation is None:
                raise CustomerAdvanceError("Receivable obligation was not found in this ledger.")
            if str(obligation[0]) != str(party_id) or obligation[1] != "receivable":
                raise CustomerAdvanceError("Advance and receivable must belong to the same customer.")
            if str(obligation[2]).strip().upper() != currency:
                raise CustomerAdvanceError("Advance and receivable currencies must match.")
            if obligation[5] not in ("open", "partially_settled"):
                raise CustomerAdvanceError("Only open receivables can receive an application.")
            if str(obligation[6]).strip().upper() != base or obligation[7] is None:
                raise CustomerAdvanceError("Receivable has no valid base-currency carrying snapshot.")
            cur.execute("""SELECT id,journal_id,advance_id,obligation_id,amount_minor,effective_date
                           FROM sana_customer_advance_application
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id), idempotency_key))
            prior = cur.fetchone()
            if prior:
                expected = (str(advance_id), str(obligation_id), amount_minor, effective_date)
                actual = (str(prior[2]), str(prior[3]), int(prior[4]), prior[5])
                if actual != expected:
                    raise CustomerAdvanceError("Application idempotency key was used for different data.")
                cur.execute("""SELECT status,ledger_id,source_type,source_id,fiscal_period_id,journal_date
                               FROM sana_journal WHERE id=%s""",(str(prior[1]),))
                header=cur.fetchone()
                if (header is None or header[0]!="posted" or str(header[1])!=str(ledger_id)
                    or header[2]!="customer_advance_application" or str(header[3])!=str(prior[0])
                    or str(header[4])!=str(fiscal_period_id) or header[5]!=effective_date):
                    raise CustomerAdvanceError("Stored application journal does not match the original request snapshot.")
                cur.execute("SELECT COUNT(*) FROM sana_journal_line WHERE journal_id=%s",(str(prior[1]),))
                if int(cur.fetchone()[0])!=2:
                    raise CustomerAdvanceError("Stored application journal is incomplete.")
                if owns: conn.commit()
                return UUID(str(prior[0])), UUID(str(prior[1]))
            cur.execute("""SELECT COALESCE(SUM(app.amount_minor),0)
                                  - COALESCE((SELECT SUM(r.amount_minor)
                                    FROM sana_customer_advance_application_reversal r
                                    JOIN sana_customer_advance_application a2 ON a2.id=r.application_id
                                    WHERE a2.advance_id=%s),0)
                           FROM sana_customer_advance_application app WHERE app.advance_id=%s""",
                        (str(advance_id), str(advance_id)))
            available = int(advance[3]) - int(cur.fetchone()[0])
            open_amount = int(obligation[3]) - int(obligation[4])
            if amount_minor > available or amount_minor > open_amount:
                raise CustomerAdvanceError("Application exceeds the available advance or receivable balance.")
            mappings = self._mappings.get_required_mappings(
                ledger_id=ledger_id, mapping_codes=("customer_advances", "accounts_receivable"),
                connection=conn)
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            if journal_no != int(cur.fetchone()[0]):
                raise CustomerAdvanceError("Journal number is stale; retry with the next ledger number.")
            application_id = uuid4()
            lines = (
                JournalLine(account_id=mappings["customer_advances"], party_id=party_id,
                            currency=currency, debit_minor=amount_minor,
                            base_debit_minor=amount_minor, memo="Apply customer advance liability"),
                JournalLine(account_id=mappings["accounts_receivable"], party_id=party_id,
                            currency=currency, credit_minor=amount_minor,
                            base_credit_minor=amount_minor, memo="Settle customer receivable"),
            )
            journal_id = self._journals.post(
                ledger_id=ledger_id, fiscal_period_id=fiscal_period_id, journal_no=journal_no,
                journal_date=effective_date, source_module="accounting",
                source_type="customer_advance_application", source_id=application_id,
                description="Customer advance applied to receivable", lines=lines,
                idempotency_key="advance-apply:" + idempotency_key,
                created_by=created_by, connection=conn)
            cur.execute("""INSERT INTO sana_customer_advance_application
                (id,ledger_id,advance_id,obligation_id,party_id,journal_id,currency,
                 amount_minor,base_amount_minor,effective_date,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (str(application_id),str(ledger_id),str(advance_id),str(obligation_id),
                 str(party_id),str(journal_id),currency,amount_minor,amount_minor,
                 effective_date,idempotency_key,str(created_by) if created_by else None))
            row = cur.fetchone()
            if row is None:
                raise CustomerAdvanceError("Advance application could not be persisted.")
            if owns: conn.commit()
            return UUID(str(row[0])), journal_id
        except Exception:
            if owns: conn.rollback()
            raise
        finally:
            if owns: conn.close()


    def reverse_application(self, *, ledger_id: UUID, application_id: UUID,
                            amount_minor: int, fiscal_period_id: UUID,
                            effective_date: date, journal_no: int,
                            reason: str, idempotency_key: str,
                            created_by: Optional[UUID] = None,
                            connection=None) -> tuple[UUID, UUID]:
        """Reverse an advance application through an immutable compensating journal."""
        if self._journals is None:
            raise CustomerAdvanceError("A journal posting service is required.")
        if type(amount_minor) is not int or amount_minor <= 0:
            raise CustomerAdvanceError("Reversal amount must be a positive integer.")
        if not reason or not reason.strip():
            raise CustomerAdvanceError("A reason is required for the reversal audit trail.")
        if not idempotency_key or len(idempotency_key) > 95:
            raise CustomerAdvanceError("Reversal idempotency key must be 1–95 characters.")
        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(fiscal_period_id), str(ledger_id)))
            period = cur.fetchone()
            if period is None or period[0] != "open":
                raise CustomerAdvanceError("An open fiscal period in this ledger is required.")
            if not (period[1] <= effective_date <= period[2]):
                raise CustomerAdvanceError("Reversal date is outside the selected fiscal period.")
            cur.execute("SELECT status,base_currency FROM sana_ledger WHERE id=%s FOR UPDATE",
                        (str(ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise CustomerAdvanceError("An open ledger is required.")
            base = str(ledger[1]).strip().upper()

            cur.execute("""SELECT advance_id FROM sana_customer_advance_application
                           WHERE id=%s AND ledger_id=%s""",
                        (str(application_id),str(ledger_id)))
            identity = cur.fetchone()
            if identity is None:
                raise CustomerAdvanceError("Original customer advance application was not found.")
            advance_id_for_lock = UUID(str(identity[0]))
            cur.execute("""SELECT id FROM sana_customer_advance
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(advance_id_for_lock),str(ledger_id)))
            if cur.fetchone() is None:
                raise CustomerAdvanceError("Original customer advance receipt was not found.")

            cur.execute("""SELECT id,journal_id,application_id,amount_minor,effective_date,reason
                           FROM sana_customer_advance_application_reversal
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id), idempotency_key))
            prior = cur.fetchone()
            if prior:
                expected = (str(application_id), amount_minor, effective_date, reason.strip())
                actual = (str(prior[2]), int(prior[3]), prior[4], str(prior[5]))
                if actual != expected:
                    raise CustomerAdvanceError("Reversal idempotency key was used for different data.")
                cur.execute("""SELECT status,ledger_id,source_type,source_id,fiscal_period_id,journal_date
                               FROM sana_journal WHERE id=%s""",(str(prior[1]),))
                header=cur.fetchone()
                if (header is None or header[0]!="posted" or str(header[1])!=str(ledger_id)
                    or header[2]!="customer_advance_application_reversal" or str(header[3])!=str(prior[0])
                    or str(header[4])!=str(fiscal_period_id) or header[5]!=effective_date):
                    raise CustomerAdvanceError("Stored reversal journal does not match the original request snapshot.")
                cur.execute("SELECT COUNT(*) FROM sana_journal_line WHERE journal_id=%s",(str(prior[1]),))
                if int(cur.fetchone()[0])!=2:
                    raise CustomerAdvanceError("Stored reversal journal is incomplete.")
                if owns: conn.commit()
                return UUID(str(prior[0])), UUID(str(prior[1]))

            cur.execute("""SELECT advance_id,obligation_id,party_id,currency,amount_minor,base_amount_minor
                           FROM sana_customer_advance_application
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(application_id), str(ledger_id)))
            application = cur.fetchone()
            if application is None:
                raise CustomerAdvanceError("Original customer advance application was not found.")
            advance_id, obligation_id, party_id = (UUID(str(application[0])),
                UUID(str(application[1])), UUID(str(application[2])))
            currency = str(application[3]).strip().upper()
            original_amount, original_base = int(application[4]), int(application[5])
            if currency != base or original_base != original_amount:
                raise CustomerAdvanceError("Only base-currency advance applications can be reversed in this workflow.")
            cur.execute("""SELECT COALESCE(SUM(amount_minor),0)
                           FROM sana_customer_advance_application_reversal
                           WHERE application_id=%s""", (str(application_id),))
            already_reversed = int(cur.fetchone()[0])
            if already_reversed + amount_minor > original_amount:
                raise CustomerAdvanceError("Cumulative reversals exceed the original application.")
            mappings = self._mappings.get_required_mappings(
                ledger_id=ledger_id, mapping_codes=("customer_advances", "accounts_receivable"),
                connection=conn)
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            if journal_no != int(cur.fetchone()[0]):
                raise CustomerAdvanceError("Journal number is stale; retry with the next ledger number.")
            reversal_id = uuid4()
            lines = (
                JournalLine(account_id=mappings["accounts_receivable"], party_id=party_id,
                            currency=currency, debit_minor=amount_minor,
                            base_debit_minor=amount_minor, memo="Restore customer receivable from advance reversal"),
                JournalLine(account_id=mappings["customer_advances"], party_id=party_id,
                            currency=currency, credit_minor=amount_minor,
                            base_credit_minor=amount_minor, memo="Restore customer advance liability"),
            )
            journal_id = self._journals.post(
                ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                journal_no=journal_no, journal_date=effective_date,
                source_module="accounting", source_type="customer_advance_application_reversal",
                source_id=reversal_id, description="Reverse customer advance application",
                lines=lines, idempotency_key="advance-apply-reverse:"+idempotency_key,
                created_by=created_by, connection=conn)
            cur.execute("""INSERT INTO sana_customer_advance_application_reversal
                (id,ledger_id,application_id,advance_id,obligation_id,party_id,journal_id,
                 currency,amount_minor,base_amount_minor,effective_date,reason,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (str(reversal_id),str(ledger_id),str(application_id),str(advance_id),
                 str(obligation_id),str(party_id),str(journal_id),currency,amount_minor,
                 amount_minor,effective_date,reason.strip(),idempotency_key,
                 str(created_by) if created_by else None))
            row = cur.fetchone()
            if row is None:
                raise CustomerAdvanceError("Advance application reversal could not be persisted.")
            if owns: conn.commit()
            return UUID(str(row[0])), journal_id
        except Exception:
            if owns: conn.rollback()
            raise
        finally:
            if owns: conn.close()

    def get_open_balance(self, *, ledger_id: UUID, party_id: UUID,
                         currency: str, connection=None) -> int:
        owns = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            cur.execute("""SELECT
                             COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance
                               WHERE ledger_id=%s AND party_id=%s AND currency=%s),0)
                             - COALESCE((SELECT SUM(app.amount_minor) FROM sana_customer_advance_application app
                               WHERE app.ledger_id=%s AND app.party_id=%s AND app.currency=%s),0)
                             + COALESCE((SELECT SUM(rev.amount_minor)
                               FROM sana_customer_advance_application_reversal rev
                               WHERE rev.ledger_id=%s AND rev.party_id=%s AND rev.currency=%s),0)""",
                        (str(ledger_id),str(party_id),currency.upper(),
                         str(ledger_id),str(party_id),currency.upper(),
                         str(ledger_id),str(party_id),currency.upper()))
            value = int(cur.fetchone()[0])
            if owns:
                conn.commit()
            return value
        except Exception:
            if owns:
                conn.rollback()
            raise
        finally:
            if owns:
                conn.close()
