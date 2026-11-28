"""Atomic FX settlement reversal and real refund workflow."""
from __future__ import annotations
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP
from typing import Callable, Optional
from uuid import UUID, uuid4

from .cash import CashTransaction, CashTransactionService
from .posting import JournalLine, JournalPostingService

class FXReversalError(ValueError):
    """An FX settlement reversal or refund violates accounting rules."""

@dataclass(frozen=True)
class PostedFXReversal:
    reversal_id: UUID
    refund_cash_transaction_id: UUID
    refund_cash_journal_id: UUID
    reversal_journal_id: UUID
    obligation_amount_minor: int
    restored_carrying_base_minor: int
    refund_base_minor: int

class FXSettlementReversalService:
    ROUNDING = {
        "ROUND_HALF_UP": ROUND_HALF_UP,
        "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
        "ROUND_DOWN": ROUND_DOWN,
    }

    def __init__(self, connection_factory: Callable[[], object],
                 cash_service: CashTransactionService,
                 journal_service: JournalPostingService):
        self._connection_factory = connection_factory
        self._cash = cash_service
        self._journals = journal_service

    @staticmethod
    def _proportional_target(total: int, cumulative: int, original: int, mode) -> int:
        return int((Decimal(total)*Decimal(cumulative)/Decimal(original)).quantize(
            Decimal("1"), rounding=mode))

    def reverse_and_refund(self, *, ledger_id: UUID, settlement_id: UUID,
                            obligation_amount_minor: int, refund_transaction: CashTransaction,
                            refund_exchange_rate_id: Optional[UUID], rounding_mode: str,
                            reason: str, idempotency_key: str,
                            created_by: Optional[UUID] = None,
                            connection=None) -> PostedFXReversal:
        if type(obligation_amount_minor) is not int or obligation_amount_minor <= 0:
            raise FXReversalError("Reversal allocation must be positive integer minor units.")
        if rounding_mode not in self.ROUNDING:
            raise FXReversalError("An explicit supported rounding mode is required.")
        if not reason or not reason.strip():
            raise FXReversalError("A reason is required for the audit trail.")
        if not idempotency_key or len(idempotency_key)>120:
            raise FXReversalError("A stable reversal idempotency key is required.")
        if refund_transaction.ledger_id != ledger_id:
            raise FXReversalError("Refund cash transaction must belong to the selected ledger.")

        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur=conn.cursor()
            cur.execute("""SELECT id,original_fx_settlement_id,obligation_id,obligation_amount_minor,
                                  refund_cash_transaction_id,refund_cash_journal_id,reversal_journal_id,
                                  original_settlement_amount_minor,original_settlement_base_minor,
                                  carrying_base_minor,refund_base_minor,reason,refund_currency,
                                  refund_amount_minor,refund_exchange_rate_id,refund_exchange_rate
                           FROM sana_fx_settlement_reversal
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id),idempotency_key))
            prior=cur.fetchone()
            if prior:
                expected=(str(settlement_id),str(refund_transaction.currency).upper(),
                          refund_transaction.amount_minor,refund_transaction.effective_date,
                          str(refund_exchange_rate_id) if refund_exchange_rate_id else None,
                          obligation_amount_minor,reason.strip(),rounding_mode,
                          refund_transaction.base_amount_minor)
                cur.execute("""SELECT original_fx_settlement_id,refund_currency,refund_amount_minor,
                                      effective_date,refund_exchange_rate_id,obligation_amount_minor,reason,rounding_mode,
                                      refund_base_minor
                               FROM sana_fx_settlement_reversal WHERE id=%s""",(str(prior[0]),))
                row=cur.fetchone()
                actual=(str(row[0]),str(row[1]).strip().upper(),int(row[2]),row[3],
                        str(row[4]) if row[4] else None,int(row[5]),str(row[6]),row[7],int(row[8]))
                if actual!=expected:
                    raise FXReversalError("Idempotency key was already used for a different FX reversal.")
                cur.execute("""SELECT financial_account_id,direction,amount_minor,currency,effective_date,
                                      counterparty_party_id,idempotency_key,memo,source_type,source_id,journal_id
                               FROM sana_cash_transaction WHERE id=%s""",(str(prior[4]),))
                stored_cash=cur.fetchone()
                expected_cash=(str(refund_transaction.financial_account_id),refund_transaction.direction,
                    refund_transaction.amount_minor,refund_transaction.currency.upper(),
                    refund_transaction.effective_date,
                    str(refund_transaction.counterparty_party_id) if refund_transaction.counterparty_party_id else None,
                    refund_transaction.idempotency_key,refund_transaction.memo,
                    "fx_settlement_refund",str(prior[0]),str(prior[5]))
                actual_cash=(str(stored_cash[0]),stored_cash[1],int(stored_cash[2]),
                    str(stored_cash[3]).strip().upper(),stored_cash[4],
                    str(stored_cash[5]) if stored_cash[5] else None,stored_cash[6],stored_cash[7],
                    stored_cash[8],str(stored_cash[9]) if stored_cash[9] else None,
                    str(stored_cash[10]) if stored_cash[10] else None) if stored_cash else None
                if actual_cash!=expected_cash:
                    raise FXReversalError("Idempotency key does not match the original refund cash snapshot.")
                if int(prior[10])!=refund_transaction.base_amount_minor:
                    raise FXReversalError("Idempotency key does not match the original refund base-currency amount.")
                cur.execute("SELECT DISTINCT exchange_rate FROM sana_journal_line WHERE journal_id=%s",
                            (str(prior[5]),))
                stored_refund_rates={Decimal(str(row[0])) for row in cur.fetchall()}
                if stored_refund_rates!={Decimal(str(prior[15]))}:
                    raise FXReversalError("Stored refund journal rate differs from its approved FX snapshot.")
                cur.execute("SELECT description,fiscal_period_id FROM sana_journal WHERE id=%s",
                            (str(prior[5]),))
                refund_header=cur.fetchone()
                if (refund_header is None or refund_header[0]!=refund_transaction.description
                    or str(refund_header[1])!=str(refund_transaction.fiscal_period_id)):
                    raise FXReversalError("Idempotency key does not match the original refund journal period or description.")
                if owns_connection:
                    conn.commit()
                return PostedFXReversal(UUID(str(prior[0])),UUID(str(prior[4])),
                    UUID(str(prior[5])),UUID(str(prior[6])),int(prior[3]),
                    int(prior[9]),int(prior[10]))

            # Lock fiscal period then ledger before the obligation, matching journal posting
            # and period-close lock ordering.
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(refund_transaction.fiscal_period_id),str(ledger_id)))
            period=cur.fetchone()
            if period is None or period[0]!="open":
                raise FXReversalError("An open fiscal period in this ledger is required.")
            if not period[1] <= refund_transaction.effective_date <= period[2]:
                raise FXReversalError("Refund date is outside the selected fiscal period.")
            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE",(str(ledger_id),))
            ledger_status=cur.fetchone()
            if ledger_status is None or ledger_status[0]!="open":
                raise FXReversalError("An open ledger is required.")

            cur.execute("""SELECT s.obligation_id,s.direction,s.obligation_currency,s.settlement_currency,
                                  s.base_currency,s.obligation_amount_minor,s.settlement_amount_minor,
                                  s.settlement_base_minor,s.carrying_base_minor,s.realized_gain_minor,
                                  s.realized_loss_minor,s.obligation_exchange_rate_id,s.obligation_exchange_rate,
                                  s.settlement_exchange_rate_id,s.settlement_exchange_rate,o.party_id,
                                  o.settled_minor,o.settled_base_minor,l.business_instance_id,l.base_currency
                           FROM sana_fx_settlement s
                           JOIN sana_obligation o ON o.id=s.obligation_id
                           JOIN sana_ledger l ON l.id=s.ledger_id
                           WHERE s.id=%s AND s.ledger_id=%s
                           FOR UPDATE OF s,o,l""",(str(settlement_id),str(ledger_id)))
            original=cur.fetchone()
            if original is None:
                raise FXReversalError("Original FX settlement was not found in this ledger.")
            (obligation_id,direction,obligation_currency,original_currency,base_currency,
             original_obligation_amount,original_settlement_amount,original_settlement_base,
             original_carrying_base,original_gain,original_loss,obligation_rate_id,
             obligation_rate,original_rate_id,original_rate,party_id,settled_minor,
             settled_base_minor,business_id,ledger_base)=original
            if str(base_currency).strip().upper()!=str(ledger_base).strip().upper():
                raise FXReversalError("Original settlement base currency no longer matches the ledger.")
            if refund_transaction.counterparty_party_id is None or str(refund_transaction.counterparty_party_id)!=str(party_id):
                raise FXReversalError("Refund must identify the original obligation counterparty.")
            expected_direction="O" if direction=="receivable" else "I"
            if refund_transaction.direction!=expected_direction:
                raise FXReversalError("Refund direction must oppose the original settlement cash movement.")
            if refund_transaction.effective_date is None:
                raise FXReversalError("Refund effective date is required.")

            cur.execute("""SELECT COALESCE(SUM(obligation_amount_minor),0),
                                  COALESCE(SUM(original_settlement_amount_minor),0),
                                  COALESCE(SUM(original_settlement_base_minor),0),
                                  COALESCE(SUM(carrying_base_minor),0)
                           FROM sana_fx_settlement_reversal
                           WHERE original_fx_settlement_id=%s""",(str(settlement_id),))
            reversed_totals=cur.fetchone()
            already=int(reversed_totals[0])
            if already+obligation_amount_minor>int(original_obligation_amount):
                raise FXReversalError("Cumulative reversals exceed the original FX settlement allocation.")
            if int(settled_minor)<obligation_amount_minor:
                raise FXReversalError("Reversal exceeds the obligation's current settled balance.")

            cumulative=already+obligation_amount_minor
            mode=self.ROUNDING[rounding_mode]
            target_settlement=self._proportional_target(int(original_settlement_amount),cumulative,
                                                        int(original_obligation_amount),mode)
            target_settlement_base=self._proportional_target(int(original_settlement_base),cumulative,
                                                             int(original_obligation_amount),mode)
            target_carrying=self._proportional_target(int(original_carrying_base),cumulative,
                                                       int(original_obligation_amount),mode)
            settlement_part=target_settlement-int(reversed_totals[1])
            settlement_base_part=target_settlement_base-int(reversed_totals[2])
            carrying_part=target_carrying-int(reversed_totals[3])
            if min(settlement_part,settlement_base_part,carrying_part)<=0:
                raise FXReversalError("Rounded reversal portion is zero; increase the reversal allocation.")
            reversed_gain=max(settlement_base_part-carrying_part,0) if int(original_gain)>0 else 0
            reversed_loss=max(carrying_part-settlement_base_part,0) if int(original_loss)>0 else 0

            refund_currency=refund_transaction.currency.strip().upper()
            cur.execute("""SELECT c.minor_unit_digits,bc.is_enabled
                           FROM sana_currency c JOIN sana_business_currency bc
                             ON bc.currency_code=c.code AND bc.business_instance_id=%s
                           WHERE c.code=%s AND c.is_active=true""",(str(business_id),refund_currency))
            currency_row=cur.fetchone()
            if currency_row is None or not currency_row[1]:
                raise FXReversalError("Refund currency must be active and enabled for this business.")
            if refund_currency==str(base_currency).strip().upper():
                if refund_exchange_rate_id is not None:
                    raise FXReversalError("Base-currency refund must not reference an FX rate.")
                refund_rate=Decimal("1")
            else:
                if refund_exchange_rate_id is None:
                    raise FXReversalError("Foreign-currency refund requires an approved exchange-rate ID.")
                cur.execute("""SELECT rate FROM sana_exchange_rate
                               WHERE id=%s AND business_instance_id=%s
                                 AND base_currency=%s AND quote_currency=%s
                                 AND status='approved'
                                 AND effective_at < (%s + INTERVAL '1 day')""",
                            (str(refund_exchange_rate_id),str(business_id),refund_currency,
                             str(base_currency).strip().upper(),refund_transaction.effective_date))
                rate_row=cur.fetchone()
                if rate_row is None:
                    raise FXReversalError("Refund exchange rate is not approved and effective.")
                refund_rate=Decimal(str(rate_row[0]))
            if refund_transaction.base_amount_minor<=0:
                raise FXReversalError("Refund base amount must be positive.")
            # The cash transaction must carry the exact base amount computed by the approved rate.
            from .currency import convert_minor_units, CurrencyAmountError
            try:
                cur.execute("SELECT minor_unit_digits FROM sana_currency WHERE code=%s AND is_active=true",
                            (str(base_currency).strip().upper(),))
                base_precision_row=cur.fetchone()
                if base_precision_row is None:
                    raise FXReversalError("Ledger base currency precision metadata is missing.")
                expected_refund_base=convert_minor_units(
                    refund_transaction.amount_minor,int(currency_row[0]),
                    int(base_precision_row[0]),refund_rate,rounding=mode)
            except (CurrencyAmountError,TypeError,ValueError,IndexError) as exc:
                raise FXReversalError(f"Refund currency conversion failed: {exc}") from exc
            if expected_refund_base!=refund_transaction.base_amount_minor:
                raise FXReversalError("Refund base amount does not match its approved exchange-rate conversion.")

            required={"fx_settlement_clearing",
                      "accounts_receivable" if direction=="receivable" else "accounts_payable"}
            difference=refund_transaction.base_amount_minor-settlement_base_part
            if reversed_gain or (direction=="receivable" and difference<0) or (direction=="payable" and difference>0):
                required.add("fx_realized_gain")
            if reversed_loss or (direction=="receivable" and difference>0) or (direction=="payable" and difference<0):
                required.add("fx_realized_loss")
            cur.execute("""SELECT mapping_code,account_id FROM sana_ledger_account_mapping
                           WHERE ledger_id=%s AND mapping_code=ANY(%s)""",(str(ledger_id),sorted(required)))
            mappings={row[0]:UUID(str(row[1])) for row in cur.fetchall()}
            if set(mappings)!=required:
                raise FXReversalError("Missing ledger account mappings: "+", ".join(sorted(required-set(mappings))))

            reversal_id=uuid4()
            cash_item=replace(refund_transaction,
                counter_account_id=mappings["fx_settlement_clearing"],
                source_module="accounting",source_type="fx_settlement_refund",
                source_id=reversal_id,created_by=created_by or refund_transaction.created_by,
                exchange_rate=format(refund_rate,".12f"))
            refund_cash_id,refund_cash_journal=self._cash.record(cash_item,connection=conn)

            clearing=mappings["fx_settlement_clearing"]
            control=mappings["accounts_receivable" if direction=="receivable" else "accounts_payable"]
            lines=[]
            if direction=="receivable":
                lines.append(JournalLine(account_id=control,party_id=UUID(str(party_id)),
                    currency=str(obligation_currency).strip(),debit_minor=obligation_amount_minor,
                    base_debit_minor=carrying_part,exchange_rate=format(Decimal(str(obligation_rate)),".12f"),
                    memo="Restore receivable from FX settlement reversal"))
                lines.append(JournalLine(account_id=clearing,currency=str(original_currency).strip(),
                    credit_minor=settlement_part,base_credit_minor=settlement_base_part,
                    exchange_rate=format(Decimal(str(original_rate)),".12f"),
                    memo="Reverse original FX settlement clearing"))
                if reversed_gain:
                    lines.append(JournalLine(account_id=mappings["fx_realized_gain"],
                        currency=str(base_currency).strip(),debit_minor=reversed_gain,
                        base_debit_minor=reversed_gain,exchange_rate="1",memo="Reverse original realized FX gain"))
                if reversed_loss:
                    lines.append(JournalLine(account_id=mappings["fx_realized_loss"],
                        currency=str(base_currency).strip(),credit_minor=reversed_loss,
                        base_credit_minor=reversed_loss,exchange_rate="1",memo="Reverse original realized FX loss"))
                difference=refund_transaction.base_amount_minor-settlement_base_part
                if difference>0:
                    lines.extend((
                        JournalLine(account_id=mappings["fx_realized_loss"],currency=str(base_currency).strip(),
                            debit_minor=difference,base_debit_minor=difference,exchange_rate="1",
                            memo="FX loss on refund-rate difference"),
                        JournalLine(account_id=clearing,currency=str(base_currency).strip(),
                            credit_minor=difference,base_credit_minor=difference,exchange_rate="1",
                            memo="Clear refund-rate difference"),
                    ))
                elif difference<0:
                    lines.extend((
                        JournalLine(account_id=clearing,currency=str(base_currency).strip(),
                            debit_minor=-difference,base_debit_minor=-difference,exchange_rate="1",
                            memo="Clear refund-rate difference"),
                        JournalLine(account_id=mappings["fx_realized_gain"],currency=str(base_currency).strip(),
                            credit_minor=-difference,base_credit_minor=-difference,exchange_rate="1",
                            memo="FX gain on refund-rate difference"),
                    ))
            else:
                lines.append(JournalLine(account_id=clearing,currency=str(original_currency).strip(),
                    debit_minor=settlement_part,base_debit_minor=settlement_base_part,
                    exchange_rate=format(Decimal(str(original_rate)),".12f"),
                    memo="Reverse original FX settlement clearing"))
                lines.append(JournalLine(account_id=control,party_id=UUID(str(party_id)),
                    currency=str(obligation_currency).strip(),credit_minor=obligation_amount_minor,
                    base_credit_minor=carrying_part,exchange_rate=format(Decimal(str(obligation_rate)),".12f"),
                    memo="Restore payable from FX settlement reversal"))
                if reversed_gain:
                    lines.append(JournalLine(account_id=mappings["fx_realized_gain"],
                        currency=str(base_currency).strip(),debit_minor=reversed_gain,
                        base_debit_minor=reversed_gain,exchange_rate="1",memo="Reverse original realized FX gain"))
                if reversed_loss:
                    lines.append(JournalLine(account_id=mappings["fx_realized_loss"],
                        currency=str(base_currency).strip(),credit_minor=reversed_loss,
                        base_credit_minor=reversed_loss,exchange_rate="1",memo="Reverse original realized FX loss"))
                difference=refund_transaction.base_amount_minor-settlement_base_part
                if difference>0:
                    lines.extend((
                        JournalLine(account_id=clearing,currency=str(base_currency).strip(),
                            debit_minor=difference,base_debit_minor=difference,exchange_rate="1",
                            memo="Clear refund-rate difference"),
                        JournalLine(account_id=mappings["fx_realized_gain"],currency=str(base_currency).strip(),
                            credit_minor=difference,base_credit_minor=difference,exchange_rate="1",
                            memo="FX gain on supplier refund-rate difference"),
                    ))
                elif difference<0:
                    lines.extend((
                        JournalLine(account_id=mappings["fx_realized_loss"],currency=str(base_currency).strip(),
                            debit_minor=-difference,base_debit_minor=-difference,exchange_rate="1",
                            memo="FX loss on supplier refund-rate difference"),
                        JournalLine(account_id=clearing,currency=str(base_currency).strip(),
                            credit_minor=-difference,base_credit_minor=-difference,exchange_rate="1",
                            memo="Clear refund-rate difference"),
                    ))

            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            journal_no=int(cur.fetchone()[0])
            reversal_journal=self._journals.post(
                ledger_id=ledger_id,fiscal_period_id=refund_transaction.fiscal_period_id,
                journal_no=journal_no,journal_date=refund_transaction.effective_date,
                source_module="accounting",source_type="fx_settlement_reversal",source_id=reversal_id,
                description=f"Reverse FX settlement {settlement_id}: {reason.strip()}",
                lines=lines,idempotency_key="fx-reversal:"+idempotency_key,
                created_by=created_by,connection=conn)

            cur.execute("""INSERT INTO sana_fx_settlement_reversal
                (id,ledger_id,original_fx_settlement_id,obligation_id,refund_cash_transaction_id,
                 refund_cash_journal_id,reversal_journal_id,obligation_amount_minor,
                 original_settlement_amount_minor,original_settlement_base_minor,carrying_base_minor,
                 reversed_realized_gain_minor,reversed_realized_loss_minor,refund_currency,
                 refund_amount_minor,refund_base_minor,refund_exchange_rate_id,refund_exchange_rate,
                 rounding_mode,reason,effective_date,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(reversal_id),str(ledger_id),str(settlement_id),str(obligation_id),
                 str(refund_cash_id),str(refund_cash_journal),str(reversal_journal),
                 obligation_amount_minor,settlement_part,settlement_base_part,carrying_part,
                 reversed_gain,reversed_loss,refund_currency,refund_transaction.amount_minor,
                 refund_transaction.base_amount_minor,str(refund_exchange_rate_id) if refund_exchange_rate_id else None,
                 str(refund_rate),rounding_mode,reason.strip(),refund_transaction.effective_date,
                 idempotency_key,str(created_by) if created_by else None))
            if owns_connection:
                conn.commit()
            return PostedFXReversal(reversal_id,refund_cash_id,refund_cash_journal,
                                    reversal_journal,obligation_amount_minor,carrying_part,
                                    refund_transaction.base_amount_minor)
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
