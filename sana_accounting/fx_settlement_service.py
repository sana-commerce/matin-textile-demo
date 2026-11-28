"""Atomic posting service for cross-currency receivable/payable settlements."""
from __future__ import annotations
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Callable, Optional
from uuid import UUID, uuid4

from .cash import CashTransaction, CashTransactionService
from .fx_settlements import FXSettlementError, RealizedFXResult, calculate_realized_fx
from .posting import JournalLine, JournalPostingService

class FXSettlementServiceError(ValueError):
    """An FX settlement cannot be safely validated or posted."""

@dataclass(frozen=True)
class PostedFXSettlement:
    settlement_id: UUID
    cash_transaction_id: UUID
    cash_journal_id: UUID
    settlement_journal_id: UUID
    calculation: RealizedFXResult

class FXSettlementService:
    """Post cash movement, obligation clearing and realized FX in one DB transaction.

    Rates are resolved by approved registry ID. The supplied CashTransaction is
    treated as the actual payment leg; its base amount must match the computed
    approved-rate conversion exactly.
    """
    ROUNDING = {
        "ROUND_HALF_UP": "half_up",
        "ROUND_HALF_EVEN": "half_even",
        "ROUND_DOWN": "down",
    }

    def __init__(self, connection_factory: Callable[[], object],
                 cash_service: CashTransactionService,
                 journal_service: JournalPostingService):
        self._connection_factory = connection_factory
        self._cash = cash_service
        self._journals = journal_service

    def settle(self, *, ledger_id: UUID, obligation_id: UUID,
               obligation_amount_minor: int, cash_transaction: CashTransaction,
               settlement_exchange_rate_id: Optional[UUID],
               rounding_mode: str, idempotency_key: str,
               created_by: Optional[UUID] = None, connection=None) -> PostedFXSettlement:
        if type(obligation_amount_minor) is not int or obligation_amount_minor <= 0:
            raise FXSettlementServiceError("Obligation allocation must be positive integer minor units.")
        if rounding_mode not in self.ROUNDING:
            raise FXSettlementServiceError("An explicit supported rounding mode is required.")
        if not idempotency_key or len(idempotency_key) > 120:
            raise FXSettlementServiceError("A stable FX settlement idempotency key is required.")
        if cash_transaction.ledger_id != ledger_id:
            raise FXSettlementServiceError("Cash transaction must belong to the selected ledger.")
        if cash_transaction.direction not in ("I", "O"):
            raise FXSettlementServiceError("Cash transaction direction must be I or O.")

        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Match JournalPostingService lock order to avoid deadlocks with period close:
            # fiscal period first, then ledger, then the open-item obligation.
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(cash_transaction.fiscal_period_id), str(ledger_id)))
            period = cur.fetchone()
            if period is None or period[0] != "open":
                raise FXSettlementServiceError("An open fiscal period in this ledger is required.")
            if not (period[1] <= cash_transaction.effective_date <= period[2]):
                raise FXSettlementServiceError("FX settlement date is outside the selected fiscal period.")
            cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE", (str(ledger_id),))
            ledger_status = cur.fetchone()
            if ledger_status is None or ledger_status[0] != "open":
                raise FXSettlementServiceError("An open ledger is required.")

            cur.execute("""SELECT id,obligation_id,cash_transaction_id,obligation_amount_minor,
                                  settlement_amount_minor,settlement_currency,effective_date,
                                  settlement_exchange_rate_id,rounding_mode,settlement_base_minor
                           FROM sana_fx_settlement
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id), idempotency_key))
            prior = cur.fetchone()
            if prior:
                expected = (str(obligation_id), obligation_amount_minor,
                            cash_transaction.amount_minor, cash_transaction.currency.upper(),
                            cash_transaction.effective_date,
                            str(settlement_exchange_rate_id) if settlement_exchange_rate_id else None,
                            rounding_mode,cash_transaction.base_amount_minor)
                actual = (str(prior[1]), int(prior[3]), int(prior[4]),
                          str(prior[5]).strip().upper(), prior[6],
                          str(prior[7]) if prior[7] else None, prior[8],int(prior[9]))
                if actual != expected:
                    raise FXSettlementServiceError("Idempotency key was already used for a different FX settlement.")
                cur.execute("SELECT cash_journal_id,settlement_journal_id FROM sana_fx_settlement WHERE id=%s",
                            (str(prior[0]),))
                journals = cur.fetchone()
                if journals is None:
                    raise FXSettlementServiceError("Stored FX settlement is missing linked journals.")
                cur.execute("""SELECT financial_account_id,direction,amount_minor,currency,effective_date,
                                      counterparty_party_id,idempotency_key,memo,source_type,source_id,journal_id
                               FROM sana_cash_transaction WHERE id=%s""", (str(prior[2]),))
                stored_cash = cur.fetchone()
                expected_cash = (str(cash_transaction.financial_account_id),cash_transaction.direction,
                    cash_transaction.amount_minor,cash_transaction.currency.upper(),cash_transaction.effective_date,
                    str(cash_transaction.counterparty_party_id) if cash_transaction.counterparty_party_id else None,
                    cash_transaction.idempotency_key,cash_transaction.memo,"fx_settlement",str(prior[0]),
                    str(journals[0]))
                actual_cash = (str(stored_cash[0]),stored_cash[1],int(stored_cash[2]),
                    str(stored_cash[3]).strip().upper(),stored_cash[4],
                    str(stored_cash[5]) if stored_cash[5] else None,stored_cash[6],stored_cash[7],
                    stored_cash[8],str(stored_cash[9]) if stored_cash[9] else None,
                    str(stored_cash[10]) if stored_cash[10] else None) if stored_cash else None
                if actual_cash != expected_cash:
                    raise FXSettlementServiceError("Idempotency key does not match the original cash account/payment snapshot.")
                cur.execute("SELECT description,fiscal_period_id FROM sana_journal WHERE id=%s",
                            (str(journals[0]),))
                cash_journal_header=cur.fetchone()
                if (cash_journal_header is None or cash_journal_header[0]!=cash_transaction.description
                    or str(cash_journal_header[1])!=str(cash_transaction.fiscal_period_id)):
                    raise FXSettlementServiceError("Idempotency key does not match the original cash journal period or description.")
                # Reconstruct the immutable calculation snapshot from the stored row.
                cur.execute("""SELECT obligation_currency,settlement_currency,base_currency,
                                      obligation_amount_minor,settlement_amount_minor,carrying_base_minor,
                                      settlement_base_minor,realized_gain_minor,realized_loss_minor,
                                      obligation_exchange_rate,settlement_exchange_rate
                               FROM sana_fx_settlement WHERE id=%s""", (str(prior[0]),))
                row = cur.fetchone()
                cur.execute("SELECT DISTINCT exchange_rate FROM sana_journal_line WHERE journal_id=%s",
                            (str(journals[0]),))
                stored_cash_rates={Decimal(str(rate_row[0])) for rate_row in cur.fetchall()}
                if stored_cash_rates!={Decimal(str(row[10]))}:
                    raise FXSettlementServiceError("Stored cash journal rate differs from the approved FX snapshot.")
                result = RealizedFXResult(
                    str(row[0]).strip(), str(row[1]).strip(), str(row[2]).strip(),
                    int(row[3]), int(row[4]), int(row[5]), int(row[6]),
                    int(row[7]), int(row[8]), Decimal(str(row[9])), Decimal(str(row[10])),
                )
                if owns_connection:
                    conn.commit()
                return PostedFXSettlement(UUID(str(prior[0])),
                    UUID(str(prior[2])), UUID(str(journals[0])), UUID(str(journals[1])), result)

            cur.execute("""SELECT o.party_id,o.direction,o.currency,o.amount_minor,o.settled_minor,
                                  o.base_currency,o.amount_base_minor,o.open_base_carrying_minor,
                                  o.currency_minor_unit_digits,o.base_currency_minor_unit_digits,
                                  o.exchange_rate_id,o.exchange_rate,o.fx_rounding_mode,
                                  l.base_currency,bi.id
                           FROM sana_obligation o
                           JOIN sana_ledger l ON l.id=o.ledger_id
                           JOIN sana_business_instance bi ON bi.id=l.business_instance_id
                           WHERE o.id=%s AND o.ledger_id=%s AND l.status='open'
                           FOR UPDATE OF o,l""", (str(obligation_id), str(ledger_id)))
            obligation = cur.fetchone()
            if obligation is None:
                raise FXSettlementServiceError("An open obligation in this ledger is required.")
            (party_id,direction,obligation_currency,obligation_total,obligation_settled,
             obligation_base,obligation_base_total,open_base,obligation_digits,base_digits,
             obligation_rate_id,obligation_rate,obligation_rounding,base_currency,business_id) = obligation
            obligation_currency = str(obligation_currency).strip().upper()
            base_currency = str(base_currency).strip().upper()
            settlement_currency = cash_transaction.currency.strip().upper()
            if str(obligation_base).strip().upper() != base_currency or open_base is None:
                raise FXSettlementServiceError("Obligation has no complete historical base-currency carrying snapshot.")
            remaining = int(obligation_total) - int(obligation_settled)
            if obligation_amount_minor > remaining:
                raise FXSettlementServiceError("Settlement allocation exceeds the remaining obligation.")
            expected_direction = "I" if direction == "receivable" else "O"
            if cash_transaction.direction != expected_direction:
                raise FXSettlementServiceError("Cash direction does not match receivable/payable direction.")
            if cash_transaction.counterparty_party_id is None or str(cash_transaction.counterparty_party_id) != str(party_id):
                raise FXSettlementServiceError("Cash transaction must identify the obligation counterparty.")
            if cash_transaction.effective_date is None:
                raise FXSettlementServiceError("Cash effective date is required.")

            cur.execute("""SELECT c.minor_unit_digits,bc.is_enabled
                           FROM sana_currency c
                           JOIN sana_business_currency bc
                             ON bc.currency_code=c.code AND bc.business_instance_id=%s
                           WHERE c.code=%s AND c.is_active=true""",
                        (str(business_id), settlement_currency))
            settlement_currency_row = cur.fetchone()
            if settlement_currency_row is None or not settlement_currency_row[1]:
                raise FXSettlementServiceError("Settlement currency must be active and enabled for this business.")
            settlement_digits = int(settlement_currency_row[0])

            if obligation_currency == base_currency:
                obligation_rate_value = Decimal("1")
                if obligation_rate_id is not None or Decimal(str(obligation_rate)) != 1:
                    raise FXSettlementServiceError("Base-currency obligation must have rate 1 and no FX reference.")
            else:
                if obligation_rate_id is None:
                    raise FXSettlementServiceError("Foreign-currency obligation is missing its approved invoice FX rate.")
                cur.execute("""SELECT rate FROM sana_exchange_rate
                               WHERE id=%s AND business_instance_id=%s
                                 AND base_currency=%s AND quote_currency=%s
                                 AND status='approved'
                                 AND effective_at < (%s + INTERVAL '1 day')""",
                            (str(obligation_rate_id),str(business_id),obligation_currency,
                             base_currency,cash_transaction.effective_date))
                rate_row = cur.fetchone()
                if rate_row is None or Decimal(str(rate_row[0])) != Decimal(str(obligation_rate)):
                    raise FXSettlementServiceError("Original obligation rate is not an approved rate valid for settlement date.")
                obligation_rate_value = Decimal(str(obligation_rate))

            if settlement_currency == base_currency:
                if settlement_exchange_rate_id is not None:
                    raise FXSettlementServiceError("Base-currency payment must not reference an FX rate.")
                settlement_rate_value = Decimal("1")
            else:
                if settlement_exchange_rate_id is None:
                    raise FXSettlementServiceError("Foreign-currency payment requires an approved exchange-rate ID.")
                cur.execute("""SELECT rate FROM sana_exchange_rate
                               WHERE id=%s AND business_instance_id=%s
                                 AND base_currency=%s AND quote_currency=%s
                                 AND status='approved'
                                 AND effective_at < (%s + INTERVAL '1 day')""",
                            (str(settlement_exchange_rate_id),str(business_id),settlement_currency,
                             base_currency,cash_transaction.effective_date))
                rate_row = cur.fetchone()
                if rate_row is None:
                    raise FXSettlementServiceError("Settlement exchange rate is not approved and effective.")
                settlement_rate_value = Decimal(str(rate_row[0]))

            try:
                calculation = calculate_realized_fx(
                    direction=direction, obligation_currency=obligation_currency,
                    settlement_currency=settlement_currency, base_currency=base_currency,
                    obligation_outstanding_minor=remaining,
                    obligation_settlement_minor=obligation_amount_minor,
                    carrying_base_outstanding_minor=int(open_base),
                    settlement_amount_minor=cash_transaction.amount_minor,
                    obligation_minor_digits=int(obligation_digits),
                    settlement_minor_digits=settlement_digits,
                    base_minor_digits=int(base_digits),
                    obligation_base_rate=obligation_rate_value,
                    settlement_base_rate=settlement_rate_value,
                    rounding=self.ROUNDING[rounding_mode],
                )
            except (FXSettlementError, TypeError, ValueError) as exc:
                raise FXSettlementServiceError(str(exc)) from exc
            if cash_transaction.base_amount_minor != calculation.settlement_base_minor:
                raise FXSettlementServiceError("Cash base amount must exactly match the approved-rate conversion.")

            mappings = {}
            required = ("fx_settlement_clearing",
                        "accounts_receivable" if direction == "receivable" else "accounts_payable")
            if calculation.realized_gain_minor:
                required += ("fx_realized_gain",)
            if calculation.realized_loss_minor:
                required += ("fx_realized_loss",)
            cur.execute("""SELECT mapping_code,account_id FROM sana_ledger_account_mapping
                           WHERE ledger_id=%s AND mapping_code=ANY(%s)""",
                        (str(ledger_id),list(required)))
            mappings = {row[0]: UUID(str(row[1])) for row in cur.fetchall()}
            if set(mappings) != set(required):
                missing = sorted(set(required)-set(mappings))
                raise FXSettlementServiceError("Missing ledger account mappings: "+", ".join(missing))

            settlement_id = uuid4()
            cash_item = replace(
                cash_transaction, counter_account_id=mappings["fx_settlement_clearing"],
                base_amount_minor=calculation.settlement_base_minor,
                source_module="accounting", source_type="fx_settlement",
                source_id=settlement_id, created_by=created_by or cash_transaction.created_by,
                exchange_rate=format(settlement_rate_value, ".12f"),
            )
            cash_id, cash_journal_id = self._cash.record(cash_item, connection=conn)

            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            journal_no = int(cur.fetchone()[0])
            clearing = mappings["fx_settlement_clearing"]
            control = mappings["accounts_receivable" if direction == "receivable" else "accounts_payable"]
            lines = []
            if direction == "receivable":
                lines.append(JournalLine(
                    account_id=clearing, currency=settlement_currency,
                    debit_minor=calculation.settlement_amount_minor,
                    base_debit_minor=calculation.settlement_base_minor,
                    exchange_rate=format(settlement_rate_value, ".12f"),
                    memo="Clear FX settlement holding account",
                ))
                lines.append(JournalLine(
                    account_id=control, party_id=UUID(str(party_id)), currency=obligation_currency,
                    credit_minor=calculation.obligation_amount_minor,
                    base_credit_minor=calculation.carrying_base_minor,
                    exchange_rate=format(obligation_rate_value, ".12f"),
                    memo="Settle receivable in original obligation currency",
                ))
                if calculation.realized_gain_minor:
                    lines.append(JournalLine(account_id=mappings["fx_realized_gain"],
                        currency=base_currency, credit_minor=calculation.realized_gain_minor,
                        base_credit_minor=calculation.realized_gain_minor, exchange_rate="1",
                        memo="Realized FX gain"))
                if calculation.realized_loss_minor:
                    lines.append(JournalLine(account_id=mappings["fx_realized_loss"],
                        currency=base_currency, debit_minor=calculation.realized_loss_minor,
                        base_debit_minor=calculation.realized_loss_minor, exchange_rate="1",
                        memo="Realized FX loss"))
            else:
                lines.append(JournalLine(
                    account_id=control, party_id=UUID(str(party_id)), currency=obligation_currency,
                    debit_minor=calculation.obligation_amount_minor,
                    base_debit_minor=calculation.carrying_base_minor,
                    exchange_rate=format(obligation_rate_value, ".12f"),
                    memo="Settle payable in original obligation currency",
                ))
                lines.append(JournalLine(
                    account_id=clearing, currency=settlement_currency,
                    credit_minor=calculation.settlement_amount_minor,
                    base_credit_minor=calculation.settlement_base_minor,
                    exchange_rate=format(settlement_rate_value, ".12f"),
                    memo="Clear FX settlement holding account",
                ))
                if calculation.realized_gain_minor:
                    lines.append(JournalLine(account_id=mappings["fx_realized_gain"],
                        currency=base_currency, credit_minor=calculation.realized_gain_minor,
                        base_credit_minor=calculation.realized_gain_minor, exchange_rate="1",
                        memo="Realized FX gain"))
                if calculation.realized_loss_minor:
                    lines.append(JournalLine(account_id=mappings["fx_realized_loss"],
                        currency=base_currency, debit_minor=calculation.realized_loss_minor,
                        base_debit_minor=calculation.realized_loss_minor, exchange_rate="1",
                        memo="Realized FX loss"))

            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger_id),))
            journal_no = int(cur.fetchone()[0])
            settlement_journal_id = self._journals.post(
                ledger_id=ledger_id, fiscal_period_id=cash_transaction.fiscal_period_id,
                journal_no=journal_no, journal_date=cash_transaction.effective_date,
                source_module="accounting", source_type="fx_settlement", source_id=settlement_id,
                description=f"FX settlement for obligation {obligation_id}",
                lines=lines, idempotency_key="fx-settlement:"+idempotency_key,
                created_by=created_by, connection=conn,
            )
            cur.execute("""INSERT INTO sana_fx_settlement
                (id,ledger_id,obligation_id,cash_transaction_id,cash_journal_id,settlement_journal_id,
                 direction,obligation_currency,settlement_currency,base_currency,
                 obligation_amount_minor,settlement_amount_minor,carrying_base_minor,settlement_base_minor,
                 realized_gain_minor,realized_loss_minor,obligation_exchange_rate_id,
                 obligation_exchange_rate,settlement_exchange_rate_id,settlement_exchange_rate,
                 rounding_mode,effective_date,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(settlement_id),str(ledger_id),str(obligation_id),str(cash_id),
                 str(cash_journal_id),str(settlement_journal_id),direction,obligation_currency,
                 settlement_currency,base_currency,calculation.obligation_amount_minor,
                 calculation.settlement_amount_minor,calculation.carrying_base_minor,
                 calculation.settlement_base_minor,calculation.realized_gain_minor,
                 calculation.realized_loss_minor,str(obligation_rate_id) if obligation_rate_id else None,
                 str(obligation_rate_value),str(settlement_exchange_rate_id) if settlement_exchange_rate_id else None,
                 str(settlement_rate_value),rounding_mode,cash_transaction.effective_date,
                 idempotency_key,str(created_by) if created_by else None))
            if owns_connection:
                conn.commit()
            return PostedFXSettlement(settlement_id,cash_id,cash_journal_id,settlement_journal_id,calculation)
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
