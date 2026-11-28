"""Transactional FX-aware customer advance application and reversal service."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Callable, Optional
from uuid import UUID, uuid4

from .account_mappings import LedgerAccountMappingService
from .fx_customer_advances import (
    FXCustomerAdvanceCalculationError,
    calculate_fx_advance_application,
    cumulative_reversal_component,
)
from .posting import JournalLine, JournalPostingService


class FXCustomerAdvanceServiceError(ValueError):
    """An FX customer advance application cannot be safely posted."""


@dataclass(frozen=True)
class PostedFXAdvanceApplication:
    application_id: UUID
    journal_id: UUID
    native_amount_minor: int
    advance_base_released_minor: int
    receivable_base_settled_minor: int
    realized_gain_minor: int
    realized_loss_minor: int


@dataclass(frozen=True)
class PostedFXAdvanceReversal:
    reversal_id: UUID
    journal_id: UUID
    native_amount_minor: int
    advance_base_released_minor: int
    receivable_base_settled_minor: int
    realized_gain_minor: int
    realized_loss_minor: int


def _effective_rate(native_minor: int, base_minor: int,
                    currency_digits: int, base_digits: int) -> str:
    if native_minor <= 0 or base_minor <= 0:
        raise FXCustomerAdvanceServiceError("A positive carrying amount is required for the journal FX rate.")
    native_major = Decimal(native_minor).scaleb(-currency_digits)
    base_major = Decimal(base_minor).scaleb(-base_digits)
    return format(base_major / native_major, ".12f")


class FXCustomerAdvanceService:
    """Apply foreign-currency customer advances to receivables without cash movement.

    All amounts are minor-unit integers. The database triggers independently
    recalculate carrying values, validate journals and update the obligation.
    """

    def __init__(self, connection_factory: Callable[[], object],
                 mappings: LedgerAccountMappingService,
                 journals: JournalPostingService):
        self._connection_factory = connection_factory
        self._mappings = mappings
        self._journals = journals

    @staticmethod
    def _validate_request(amount_minor: int, idempotency_key: str, max_key: int) -> None:
        if type(amount_minor) is not int or amount_minor <= 0:
            raise FXCustomerAdvanceServiceError("The native-currency amount must be a positive integer.")
        if not idempotency_key or len(idempotency_key) > max_key:
            raise FXCustomerAdvanceServiceError("A stable idempotency key of supported length is required.")

    @staticmethod
    def _lock_period_ledger(cur, ledger_id: UUID, fiscal_period_id: UUID,
                            effective_date: date) -> str:
        cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                       WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                    (str(fiscal_period_id),str(ledger_id)))
        period=cur.fetchone()
        if period is None or period[0]!="open":
            raise FXCustomerAdvanceServiceError("An open fiscal period in this ledger is required.")
        if not (period[1] <= effective_date <= period[2]):
            raise FXCustomerAdvanceServiceError("Operation date is outside the selected fiscal period.")
        cur.execute("SELECT status,base_currency FROM sana_ledger WHERE id=%s FOR UPDATE",
                    (str(ledger_id),))
        ledger=cur.fetchone()
        if ledger is None or ledger[0]!="open":
            raise FXCustomerAdvanceServiceError("An open ledger is required.")
        return str(ledger[1]).strip().upper()

    @staticmethod
    def _lines(mappings: dict[str, UUID], *, party_id: UUID, currency: str,
               base_currency: str, amount_minor: int, advance_base_minor: int,
               receivable_base_minor: int, advance_rate: str, receivable_rate: str,
               gain_minor: int, loss_minor: int) -> tuple[JournalLine, ...]:
        lines = [
            JournalLine(account_id=mappings["customer_advances"],party_id=party_id,
                currency=currency,debit_minor=amount_minor,base_debit_minor=advance_base_minor,
                exchange_rate=advance_rate,memo="Release foreign-currency customer advance liability"),
            JournalLine(account_id=mappings["accounts_receivable"],party_id=party_id,
                currency=currency,credit_minor=amount_minor,base_credit_minor=receivable_base_minor,
                exchange_rate=receivable_rate,memo="Settle foreign-currency customer receivable"),
        ]
        if gain_minor:
            lines.append(JournalLine(account_id=mappings["fx_realized_gain"],currency=base_currency,
                credit_minor=gain_minor,base_credit_minor=gain_minor,exchange_rate="1",
                memo="Realized FX gain on customer advance application"))
        if loss_minor:
            lines.append(JournalLine(account_id=mappings["fx_realized_loss"],currency=base_currency,
                debit_minor=loss_minor,base_debit_minor=loss_minor,exchange_rate="1",
                memo="Realized FX loss on customer advance application"))
        return tuple(lines)

    def apply_to_obligation(self, *, ledger_id: UUID, advance_id: UUID,
                            obligation_id: UUID, amount_minor: int,
                            fiscal_period_id: UUID, effective_date: date,
                            journal_no: int, idempotency_key: str,
                            created_by: Optional[UUID] = None,
                            connection=None) -> PostedFXAdvanceApplication:
        self._validate_request(amount_minor,idempotency_key,104)
        owns=connection is None
        conn=connection if connection is not None else self._connection_factory()
        try:
            cur=conn.cursor()
            base=self._lock_period_ledger(cur,ledger_id,fiscal_period_id,effective_date)
            cur.execute("""SELECT party_id,currency,amount_minor,base_currency,amount_base_minor,
                                  exchange_rate_id,exchange_rate,rounding_mode,
                                  currency_minor_unit_digits,base_currency_minor_unit_digits
                           FROM sana_customer_advance
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(advance_id),str(ledger_id)))
            advance=cur.fetchone()
            if advance is None:
                raise FXCustomerAdvanceServiceError("Customer advance receipt was not found in this ledger.")
            (party_id,currency,advance_native,advance_base_currency,advance_base,
             advance_rate_id,advance_rate,advance_rounding,advance_digits,base_digits)=advance
            party_id=UUID(str(party_id)); currency=str(currency).strip().upper()
            if currency==base or str(advance_base_currency).strip().upper()!=base:
                raise FXCustomerAdvanceServiceError("This workflow requires a foreign-currency advance with a base carrying snapshot.")
            if not advance_rate_id or advance_rate is None or advance_rounding not in ("ROUND_HALF_UP","ROUND_HALF_EVEN","ROUND_DOWN"):
                raise FXCustomerAdvanceServiceError("Advance receipt FX provenance is incomplete; application is blocked.")
            if advance_digits is None or base_digits is None:
                raise FXCustomerAdvanceServiceError("Advance currency precision snapshot is missing.")

            cur.execute("""SELECT party_id,direction,currency,amount_minor,settled_minor,status,
                                  base_currency,open_base_carrying_minor,exchange_rate_id,exchange_rate,
                                  fx_rounding_mode,currency_minor_unit_digits,base_currency_minor_unit_digits
                           FROM sana_obligation WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(obligation_id),str(ledger_id)))
            obligation=cur.fetchone()
            if obligation is None:
                raise FXCustomerAdvanceServiceError("Receivable obligation was not found in this ledger.")
            (ob_party,direction,ob_currency,ob_native,ob_settled,ob_status,ob_base,
             ob_open_base,ob_rate_id,ob_rate,ob_rounding,ob_digits,ob_base_digits)=obligation
            if str(ob_party)!=str(party_id) or direction!="receivable" or str(ob_currency).strip().upper()!=currency:
                raise FXCustomerAdvanceServiceError("Advance and receivable must belong to the same customer and foreign currency.")
            if str(ob_base).strip().upper()!=base or ob_open_base is None:
                raise FXCustomerAdvanceServiceError("Receivable base carrying snapshot is missing or mismatched.")
            if ob_status not in ("open","partially_settled"):
                raise FXCustomerAdvanceServiceError("Only an open receivable can receive an advance application.")
            if not ob_rate_id or ob_rate is None or ob_rounding not in ("ROUND_HALF_UP","ROUND_HALF_EVEN","ROUND_DOWN"):
                raise FXCustomerAdvanceServiceError("Receivable FX provenance is incomplete; application is blocked.")
            if ob_digits is None or ob_base_digits is None or int(ob_base_digits)!=int(base_digits):
                raise FXCustomerAdvanceServiceError("Receivable currency precision snapshot is missing or inconsistent.")

            cur.execute("""SELECT id,journal_id,advance_id,obligation_id,amount_minor,
                                  advance_base_released_minor,receivable_base_settled_minor,
                                  realized_gain_minor,realized_loss_minor,effective_date,
                                  advance_exchange_rate_id,advance_exchange_rate,
                                  receivable_exchange_rate_id,receivable_exchange_rate,
                                  advance_rounding_mode,receivable_rounding_mode
                           FROM sana_customer_advance_fx_application
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id),idempotency_key))
            prior=cur.fetchone()
            if prior:
                if (str(prior[2])!=str(advance_id) or str(prior[3])!=str(obligation_id)
                    or int(prior[4])!=amount_minor or prior[9]!=effective_date
                    or str(prior[10])!=str(advance_rate_id)
                    or Decimal(str(prior[11]))!=Decimal(str(advance_rate))
                    or str(prior[12])!=str(ob_rate_id)
                    or Decimal(str(prior[13]))!=Decimal(str(ob_rate))
                    or prior[14]!=advance_rounding or prior[15]!=ob_rounding):
                    raise FXCustomerAdvanceServiceError("Application idempotency key was used for different data.")
                mappings=self._mappings.get_required_mappings(
                    ledger_id=ledger_id,
                    mapping_codes=("customer_advances","accounts_receivable")+
                        (("fx_realized_gain",) if int(prior[7]) else ())+
                        (("fx_realized_loss",) if int(prior[8]) else ()),
                    connection=conn)
                advance_rate_text=format(Decimal(str(prior[11])),".12f")
                ar_rate_text=_effective_rate(amount_minor,int(prior[6]),int(ob_digits),int(ob_base_digits))
                lines=self._lines(mappings,party_id=party_id,currency=currency,base_currency=base,
                    amount_minor=amount_minor,advance_base_minor=int(prior[5]),
                    receivable_base_minor=int(prior[6]),advance_rate=advance_rate_text,
                    receivable_rate=ar_rate_text,gain_minor=int(prior[7]),loss_minor=int(prior[8]))
                cur.execute("""SELECT fiscal_period_id,journal_no,journal_date,source_type,source_id,
                                      description,status,ledger_id
                               FROM sana_journal WHERE id=%s""",(str(prior[1]),))
                header=cur.fetchone()
                if (header is None or str(header[0])!=str(fiscal_period_id)
                    or header[2]!=effective_date or header[3]!="customer_advance_fx_application"
                    or str(header[4])!=str(prior[0]) or header[6]!="posted"
                    or str(header[7])!=str(ledger_id)):
                    raise FXCustomerAdvanceServiceError("Stored FX application journal header is inconsistent.")
                journal=self._journals.post(
                    ledger_id=ledger_id,fiscal_period_id=fiscal_period_id,journal_no=int(header[1]),
                    journal_date=effective_date,source_module="accounting",
                    source_type="customer_advance_fx_application",source_id=UUID(str(prior[0])),
                    description="Foreign-currency customer advance applied to receivable",
                    lines=lines,idempotency_key="advance-fx-apply:"+idempotency_key,
                    created_by=created_by,connection=conn)
                if owns: conn.commit()
                return PostedFXAdvanceApplication(UUID(str(prior[0])),journal,amount_minor,
                    int(prior[5]),int(prior[6]),int(prior[7]),int(prior[8]))

            cur.execute("""SELECT
                COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application WHERE advance_id=%s),0)
                - COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application_reversal WHERE advance_id=%s),0),
                COALESCE((SELECT SUM(advance_base_released_minor) FROM sana_customer_advance_fx_application WHERE advance_id=%s),0)
                - COALESCE((SELECT SUM(advance_base_released_minor) FROM sana_customer_advance_fx_application_reversal WHERE advance_id=%s),0)""",
                (str(advance_id),str(advance_id),str(advance_id),str(advance_id)))
            applied_native, released_base=cur.fetchone()
            calc=calculate_fx_advance_application(
                advance_native_total_minor=int(advance_native),advance_base_total_minor=int(advance_base),
                advance_native_applied_before_minor=int(applied_native or 0),
                advance_base_released_before_minor=int(released_base or 0),
                receivable_native_open_minor=int(ob_native)-int(ob_settled),
                receivable_base_open_minor=int(ob_open_base),application_native_minor=amount_minor,
                advance_rounding_mode=advance_rounding,receivable_rounding_mode=ob_rounding)
            mappings=self._mappings.get_required_mappings(
                ledger_id=ledger_id,
                mapping_codes=("customer_advances","accounts_receivable")+
                    (("fx_realized_gain",) if calc.realized_gain_minor else ())+
                    (("fx_realized_loss",) if calc.realized_loss_minor else ()),
                connection=conn)
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            if type(journal_no) is not int or journal_no!=int(cur.fetchone()[0]):
                raise FXCustomerAdvanceServiceError("Journal number is stale; retry with the next ledger number.")
            application_id=uuid4()
            ar_rate_text=_effective_rate(amount_minor,calc.receivable_base_settled_minor,
                                         int(ob_digits),int(ob_base_digits))
            lines=self._lines(mappings,party_id=party_id,currency=currency,base_currency=base,
                amount_minor=amount_minor,advance_base_minor=calc.advance_base_released_minor,
                receivable_base_minor=calc.receivable_base_settled_minor,
                advance_rate=format(Decimal(str(advance_rate)),".12f"),
                receivable_rate=ar_rate_text,gain_minor=calc.realized_gain_minor,
                loss_minor=calc.realized_loss_minor)
            journal=self._journals.post(
                ledger_id=ledger_id,fiscal_period_id=fiscal_period_id,journal_no=journal_no,
                journal_date=effective_date,source_module="accounting",
                source_type="customer_advance_fx_application",source_id=application_id,
                description="Foreign-currency customer advance applied to receivable",
                lines=lines,idempotency_key="advance-fx-apply:"+idempotency_key,
                created_by=created_by,connection=conn)
            cur.execute("""INSERT INTO sana_customer_advance_fx_application
                (id,ledger_id,advance_id,obligation_id,party_id,journal_id,currency,base_currency,
                 amount_minor,advance_base_released_minor,receivable_base_settled_minor,
                 realized_gain_minor,realized_loss_minor,advance_exchange_rate_id,advance_exchange_rate,
                 receivable_exchange_rate_id,receivable_exchange_rate,advance_rounding_mode,
                 receivable_rounding_mode,effective_date,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(application_id),str(ledger_id),str(advance_id),str(obligation_id),str(party_id),
                 str(journal),currency,base,amount_minor,calc.advance_base_released_minor,
                 calc.receivable_base_settled_minor,calc.realized_gain_minor,calc.realized_loss_minor,
                 str(advance_rate_id),str(advance_rate),str(ob_rate_id),str(ob_rate),
                 advance_rounding,ob_rounding,effective_date,idempotency_key,
                 str(created_by) if created_by else None))
            if owns: conn.commit()
            return PostedFXAdvanceApplication(application_id,journal,amount_minor,
                calc.advance_base_released_minor,calc.receivable_base_settled_minor,
                calc.realized_gain_minor,calc.realized_loss_minor)
        except FXCustomerAdvanceCalculationError as exc:
            if owns: conn.rollback()
            raise FXCustomerAdvanceServiceError(str(exc)) from exc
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
                            connection=None) -> PostedFXAdvanceReversal:
        self._validate_request(amount_minor,idempotency_key,95)
        if not reason or not reason.strip():
            raise FXCustomerAdvanceServiceError("A reason is required for the reversal audit trail.")
        owns=connection is None
        conn=connection if connection is not None else self._connection_factory()
        try:
            cur=conn.cursor()
            base=self._lock_period_ledger(cur,ledger_id,fiscal_period_id,effective_date)
            cur.execute("SELECT advance_id FROM sana_customer_advance_fx_application WHERE id=%s AND ledger_id=%s",
                        (str(application_id),str(ledger_id)))
            identity=cur.fetchone()
            if identity is None:
                raise FXCustomerAdvanceServiceError("Original FX advance application was not found.")
            advance_id=UUID(str(identity[0]))
            cur.execute("SELECT id FROM sana_customer_advance WHERE id=%s AND ledger_id=%s FOR UPDATE",
                        (str(advance_id),str(ledger_id)))
            if cur.fetchone() is None:
                raise FXCustomerAdvanceServiceError("Original customer advance receipt is missing.")
            cur.execute("""SELECT id,advance_id,obligation_id,party_id,currency,amount_minor,
                                  advance_base_released_minor,receivable_base_settled_minor,
                                  realized_gain_minor,realized_loss_minor,advance_exchange_rate,
                                  advance_rounding_mode,receivable_rounding_mode
                           FROM sana_customer_advance_fx_application
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(application_id),str(ledger_id)))
            app=cur.fetchone()
            if app is None:
                raise FXCustomerAdvanceServiceError("Original FX advance application was not found.")
            (_,app_advance,obligation_id,party_id,currency,original_native,original_advance_base,
             original_ar_base,original_gain,original_loss,advance_rate,advance_rounding,ar_rounding)=app
            if base==str(currency).strip().upper():
                raise FXCustomerAdvanceServiceError("Original application is not foreign currency.")
            cur.execute("""SELECT settled_minor,settled_base_minor,open_base_carrying_minor,status
                           FROM sana_obligation WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(obligation_id),str(ledger_id)))
            obligation=cur.fetchone()
            if obligation is None:
                raise FXCustomerAdvanceServiceError("Original receivable obligation is missing.")

            cur.execute("""SELECT id,journal_id,amount_minor,advance_base_released_minor,
                                  receivable_base_settled_minor,realized_gain_minor,realized_loss_minor,
                                  effective_date,reason
                           FROM sana_customer_advance_fx_application_reversal
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id),idempotency_key))
            prior=cur.fetchone()
            if prior:
                if (str(prior[2])=="" or int(prior[2])!=amount_minor or prior[7]!=effective_date
                    or str(prior[8])!=reason.strip()):
                    raise FXCustomerAdvanceServiceError("Reversal idempotency key was used for different data.")
                mappings=self._mappings.get_required_mappings(
                    ledger_id=ledger_id,
                    mapping_codes=("customer_advances","accounts_receivable")+
                        (("fx_realized_gain",) if int(prior[5]) else ())+
                        (("fx_realized_loss",) if int(prior[6]) else ()),
                    connection=conn)
                cur.execute("""SELECT currency_minor_unit_digits,base_currency_minor_unit_digits
                               FROM sana_obligation WHERE id=%s""",(str(obligation_id),))
                digits=cur.fetchone()
                ar_rate_text=_effective_rate(amount_minor,int(prior[4]),int(digits[0]),int(digits[1]))
                lines=self._reversal_lines(mappings,UUID(str(party_id)),str(currency).strip(),
                    base,amount_minor,int(prior[3]),int(prior[4]),format(Decimal(str(advance_rate)),".12f"),
                    ar_rate_text,int(prior[5]),int(prior[6]))
                cur.execute("""SELECT fiscal_period_id,journal_no,journal_date,source_type,source_id,status,ledger_id
                               FROM sana_journal WHERE id=%s""",(str(prior[1]),))
                header=cur.fetchone()
                if (header is None or str(header[0])!=str(fiscal_period_id) or header[2]!=effective_date
                    or header[3]!="customer_advance_fx_application_reversal"
                    or str(header[4])!=str(prior[0]) or header[5]!="posted" or str(header[6])!=str(ledger_id)):
                    raise FXCustomerAdvanceServiceError("Stored FX advance reversal journal header is inconsistent.")
                journal=self._journals.post(
                    ledger_id=ledger_id,fiscal_period_id=fiscal_period_id,journal_no=int(header[1]),
                    journal_date=effective_date,source_module="accounting",
                    source_type="customer_advance_fx_application_reversal",source_id=UUID(str(prior[0])),
                    description=f"Reverse FX customer advance application {application_id}: {reason.strip()}",
                    lines=lines,idempotency_key="advance-fx-reverse:"+idempotency_key,
                    created_by=created_by,connection=conn)
                if owns: conn.commit()
                return PostedFXAdvanceReversal(UUID(str(prior[0])),journal,amount_minor,
                    int(prior[3]),int(prior[4]),int(prior[5]),int(prior[6]))

            cur.execute("""SELECT COALESCE(SUM(amount_minor),0),
                                  COALESCE(SUM(advance_base_released_minor),0),
                                  COALESCE(SUM(receivable_base_settled_minor),0),
                                  COALESCE(SUM(realized_gain_minor),0),
                                  COALESCE(SUM(realized_loss_minor),0)
                           FROM sana_customer_advance_fx_application_reversal
                           WHERE application_id=%s""",(str(application_id),))
            prior_reversed=cur.fetchone()
            nrev, advrev, arrev, gainrev, lossrev=map(lambda x:int(x or 0),prior_reversed)
            advance_component=cumulative_reversal_component(
                original_component_minor=int(original_advance_base),original_native_minor=int(original_native),
                native_reversed_before_minor=nrev,component_reversed_before_minor=advrev,
                reversal_native_minor=amount_minor,rounding_mode=advance_rounding)
            ar_component=cumulative_reversal_component(
                original_component_minor=int(original_ar_base),original_native_minor=int(original_native),
                native_reversed_before_minor=nrev,component_reversed_before_minor=arrev,
                reversal_native_minor=amount_minor,rounding_mode=ar_rounding)
            gain_component=cumulative_reversal_component(
                original_component_minor=int(original_gain),original_native_minor=int(original_native),
                native_reversed_before_minor=nrev,component_reversed_before_minor=gainrev,
                reversal_native_minor=amount_minor,rounding_mode=advance_rounding)
            loss_component=cumulative_reversal_component(
                original_component_minor=int(original_loss),original_native_minor=int(original_native),
                native_reversed_before_minor=nrev,component_reversed_before_minor=lossrev,
                reversal_native_minor=amount_minor,rounding_mode=advance_rounding)
            if advance_component<=0 or ar_component<=0:
                raise FXCustomerAdvanceServiceError("Reversal amount is too small to produce positive carrying-value components.")
            mappings=self._mappings.get_required_mappings(
                ledger_id=ledger_id,
                mapping_codes=("customer_advances","accounts_receivable")+
                    (("fx_realized_gain",) if gain_component else ())+
                    (("fx_realized_loss",) if loss_component else ()),
                connection=conn)
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            if type(journal_no) is not int or journal_no!=int(cur.fetchone()[0]):
                raise FXCustomerAdvanceServiceError("Journal number is stale; retry with the next ledger number.")
            ar_rate_text=_effective_rate(amount_minor,ar_component,
                                         int(obligation[2] is not None and 0 or 0),0)
            # Use the original application's effective receivable carrying rate for the reversal line.
            cur.execute("""SELECT currency_minor_unit_digits,base_currency_minor_unit_digits
                           FROM sana_obligation WHERE id=%s""",(str(obligation_id),))
            digits=cur.fetchone()
            ar_rate_text=_effective_rate(amount_minor,ar_component,int(digits[0]),int(digits[1]))
            reversal_id=uuid4()
            lines=self._reversal_lines(mappings,UUID(str(party_id)),str(currency).strip(),base,
                amount_minor,advance_component,ar_component,format(Decimal(str(advance_rate)),".12f"),
                ar_rate_text,gain_component,loss_component)
            journal=self._journals.post(
                ledger_id=ledger_id,fiscal_period_id=fiscal_period_id,journal_no=journal_no,
                journal_date=effective_date,source_module="accounting",
                source_type="customer_advance_fx_application_reversal",source_id=reversal_id,
                description=f"Reverse FX customer advance application {application_id}: {reason.strip()}",
                lines=lines,idempotency_key="advance-fx-reverse:"+idempotency_key,
                created_by=created_by,connection=conn)
            cur.execute("""INSERT INTO sana_customer_advance_fx_application_reversal
                (id,ledger_id,application_id,advance_id,obligation_id,party_id,journal_id,currency,
                 amount_minor,advance_base_released_minor,receivable_base_settled_minor,
                 realized_gain_minor,realized_loss_minor,effective_date,reason,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(reversal_id),str(ledger_id),str(application_id),str(app_advance),
                 str(obligation_id),str(party_id),str(journal),str(currency).strip(),
                 amount_minor,advance_component,ar_component,gain_component,loss_component,
                 effective_date,reason.strip(),idempotency_key,str(created_by) if created_by else None))
            if owns: conn.commit()
            return PostedFXAdvanceReversal(reversal_id,journal,amount_minor,
                advance_component,ar_component,gain_component,loss_component)
        except FXCustomerAdvanceCalculationError as exc:
            if owns: conn.rollback()
            raise FXCustomerAdvanceServiceError(str(exc)) from exc
        except Exception:
            if owns: conn.rollback()
            raise
        finally:
            if owns: conn.close()

    @staticmethod
    def _reversal_lines(mappings: dict[str, UUID], party_id: UUID, currency: str,
                        base_currency: str, amount_minor: int, advance_base_minor: int,
                        receivable_base_minor: int, advance_rate: str, receivable_rate: str,
                        gain_minor: int, loss_minor: int) -> tuple[JournalLine, ...]:
        lines=[
            JournalLine(account_id=mappings["accounts_receivable"],party_id=party_id,
                currency=currency,debit_minor=amount_minor,base_debit_minor=receivable_base_minor,
                exchange_rate=receivable_rate,memo="Restore receivable from FX advance application reversal"),
            JournalLine(account_id=mappings["customer_advances"],party_id=party_id,
                currency=currency,credit_minor=amount_minor,base_credit_minor=advance_base_minor,
                exchange_rate=advance_rate,memo="Restore customer advance liability"),
        ]
        if gain_minor:
            lines.append(JournalLine(account_id=mappings["fx_realized_gain"],currency=base_currency,
                debit_minor=gain_minor,base_debit_minor=gain_minor,exchange_rate="1",
                memo="Reverse realized FX gain on customer advance application"))
        if loss_minor:
            lines.append(JournalLine(account_id=mappings["fx_realized_loss"],currency=base_currency,
                credit_minor=loss_minor,base_credit_minor=loss_minor,exchange_rate="1",
                memo="Reverse realized FX loss on customer advance application"))
        return tuple(lines)
