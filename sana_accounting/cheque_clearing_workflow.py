"""Atomic workflow for clearing a deposited customer cheque into a bank account.

Cheque earmarks remain separate from cash settlement. Clearing records the
actual bank receipt and allocates the full amount to a receivable in the same
DB transaction. This initial workflow requires the full cheque amount to be allocated to receivables so the GL control balance and obligation subledger remain exactly aligned.
"""
from __future__ import annotations

from datetime import date
from typing import Optional, Sequence
from uuid import UUID

from .cash import CashTransaction, CashTransactionService
from .obligations import SettlementService
from .treasury import ChequeTreasuryService


class ChequeClearingError(ValueError):
    """A deposited cheque cannot be safely cleared or reconciled."""


class ChequeClearingWorkflow:
    """Atomically record bank clearing, settlement allocation and custody event.

    The caller must pass one shared connection and commit/rollback the complete
    workflow. The full cleared cheque amount must be allocated to receivable
    obligations; partial allocation requires a separately mapped customer-advance account.
    """

    def __init__(self, cash: CashTransactionService,
                 settlements: SettlementService,
                 treasury: ChequeTreasuryService):
        self._cash = cash
        self._settlements = settlements
        self._treasury = treasury

    def clear_deposited_cheque(
        self, *, cheque_id: UUID, bank_financial_account_id: UUID,
        counter_account_id: UUID, fiscal_period_id: UUID,
        obligation_id: UUID, allocated_minor: int, base_amount_minor: int,
        effective_date: date, cash_idempotency_key: str,
        allocation_idempotency_key: str, connection,
        created_by: Optional[UUID] = None, memo: Optional[str] = None,
        exchange_rate: Optional[str] = None,
    ) -> tuple[UUID, UUID, UUID]:
        if connection is None:
            raise ChequeClearingError("A caller-owned shared transaction connection is required.")
        if type(allocated_minor) is not int or allocated_minor <= 0:
            raise ChequeClearingError("Allocated amount must be a positive integer.")
        if type(base_amount_minor) is not int or base_amount_minor <= 0:
            raise ChequeClearingError("Base-currency amount must be a positive integer.")
        if not cash_idempotency_key or len(cash_idempotency_key) > 120:
            raise ChequeClearingError("A stable cash-clearing idempotency key is required.")
        if not allocation_idempotency_key or len(allocation_idempotency_key) > 120:
            raise ChequeClearingError("A stable settlement-allocation idempotency key is required.")

        cur = connection.cursor()
        # Lock order follows the ledger-first convention used by cash posting.
        cur.execute("SELECT ledger_id FROM sana_cheque WHERE id=%s", (str(cheque_id),))
        cheque_ref = cur.fetchone()
        if cheque_ref is None:
            raise ChequeClearingError("Cheque does not exist.")
        ledger_id = cheque_ref[0]
        cur.execute("SELECT status FROM sana_ledger WHERE id=%s FOR UPDATE", (str(ledger_id),))
        ledger = cur.fetchone()
        if ledger is None or ledger[0] != "open":
            raise ChequeClearingError("An open ledger is required to clear a cheque.")

        cur.execute(
            """SELECT ledger_id,amount_minor,currency,status,current_holder_type,
                      received_from_party_id,deposit_financial_account_id
               FROM sana_cheque WHERE id=%s FOR UPDATE""",
            (str(cheque_id),),
        )
        cheque = cur.fetchone()
        if cheque is None or str(cheque[0]) != str(ledger_id):
            raise ChequeClearingError("Cheque could not be locked in its original ledger.")
        amount_minor, currency, status, holder_type, received_from, deposited_bank_account = (
            int(cheque[1]), str(cheque[2]).strip().upper(), cheque[3], cheque[4],
            cheque[5], cheque[6]
        )
        if status not in ("deposited", "cleared") or holder_type != "bank":
            raise ChequeClearingError("Only a cheque deposited at the bank can be cleared.")
        if (deposited_bank_account is None
            or str(deposited_bank_account) != str(bank_financial_account_id)):
            raise ChequeClearingError("Clearing bank account must match the account recorded at deposit.")
        if allocated_minor != amount_minor:
            raise ChequeClearingError(
                "The cleared cheque must be fully allocated to receivables; partial allocation needs a customer-advance posting design."
            )

        cur.execute(
            """SELECT ledger_id,currency,direction,status
               FROM sana_obligation WHERE id=%s FOR UPDATE""",
            (str(obligation_id),),
        )
        obligation = cur.fetchone()
        if obligation is None:
            raise ChequeClearingError("Receivable obligation does not exist.")
        if str(obligation[0]) != str(ledger_id):
            raise ChequeClearingError("Cheque and receivable must belong to the same ledger.")
        if str(obligation[1]).strip().upper() != currency:
            raise ChequeClearingError("Cheque and receivable currencies must match.")
        if obligation[2] != "receivable":
            raise ChequeClearingError("A customer cheque clearing can settle a receivable only.")
        if obligation[3] not in ("open", "partially_settled"):
            raise ChequeClearingError("Only an open receivable can be settled.")

        if status == "cleared":
            cur.execute(
                """SELECT id FROM sana_cash_transaction
                   WHERE ledger_id=%s AND idempotency_key=%s
                     AND source_module='treasury' AND source_type='cheque_clearing'
                     AND source_id=%s""",
                (str(ledger_id), cash_idempotency_key, str(cheque_id)),
            )
            cash_row = cur.fetchone()
            if cash_row is None:
                raise ChequeClearingError(
                    "Cheque is already marked cleared but its matching bank receipt is missing; reconcile manually."
                )
            cur.execute(
                """SELECT id,cash_transaction_id,obligation_id,allocated_minor
                   FROM sana_settlement_allocation
                   WHERE ledger_id=%s AND idempotency_key=%s""",
                (str(ledger_id), allocation_idempotency_key),
            )
            allocation_row = cur.fetchone()
            if (allocation_row is None
                or str(allocation_row[1]) != str(cash_row[0])
                or str(allocation_row[2]) != str(obligation_id)
                or int(allocation_row[3]) != allocated_minor):
                raise ChequeClearingError(
                    "Cleared cheque is missing its exact settlement allocation; reconcile manually."
                )

        cash_item = CashTransaction(
            ledger_id=UUID(str(ledger_id)),
            financial_account_id=bank_financial_account_id,
            counter_account_id=counter_account_id,
            fiscal_period_id=fiscal_period_id,
            direction="I",
            amount_minor=amount_minor,
            base_amount_minor=base_amount_minor,
            currency=currency,
            effective_date=effective_date,
            description=f"Cleared customer cheque {cheque_id}",
            idempotency_key=cash_idempotency_key,
            source_module="treasury",
            source_type="cheque_clearing",
            source_id=cheque_id,
            counterparty_party_id=UUID(str(received_from)) if received_from else None,
            created_by=created_by,
            memo=memo,
            exchange_rate=exchange_rate,
        )
        cash_id, journal_id = self._cash.record(cash_item, connection=connection)
        allocation_id = self._settlements.allocate_cash(
            ledger_id=UUID(str(ledger_id)),
            cash_transaction_id=cash_id,
            obligation_id=obligation_id,
            allocated_minor=allocated_minor,
            idempotency_key=allocation_idempotency_key,
            created_by=created_by,
            connection=connection,
        )
        if status == "deposited":
            self._treasury.change_custody(
                cheque_id=cheque_id, new_holder_type="bank",
                event_type="cleared", reference_no=str(cash_id),
                notes="Bank confirmed cheque clearing; linked cash receipt and receivable allocation.",
                actor_user_id=created_by, connection=connection,
            )
        return cash_id, journal_id, allocation_id


    def clear_deposited_cheque_split(
        self, *, cheque_id: UUID, bank_financial_account_id: UUID,
        receivables_control_account_id: UUID, fiscal_period_id: UUID,
        allocations: Sequence[tuple[UUID, int, str]], base_amount_minor: int,
        effective_date: date, cash_idempotency_key: str, connection,
        advance_idempotency_key: Optional[str] = None,
        created_by: Optional[UUID] = None, memo: Optional[str] = None,
        exchange_rate: Optional[str] = None,
    ) -> tuple[UUID, UUID, tuple[UUID, ...], Optional[UUID]]:
        """Clear one base-currency cheque and allocate it across multiple invoices.

        The one bank receipt credits the receivables control account once; its
        immutable settlement allocations distribute that credit across invoices.
        Any residual is credited to the customer-advance liability in the same
        journal and backed by an immutable advance subledger row. Foreign
        currency cheques remain intentionally rejected.
        """
        if connection is None:
            raise ChequeClearingError("A caller-owned shared transaction connection is required.")
        if not allocations:
            raise ChequeClearingError("At least one receivable allocation is required.")
        if type(base_amount_minor) is not int or base_amount_minor <= 0:
            raise ChequeClearingError("Base-currency amount must be a positive integer.")
        if not cash_idempotency_key or len(cash_idempotency_key) > 120:
            raise ChequeClearingError("A stable cash-clearing idempotency key is required.")

        normalized = []
        seen_obligations = set()
        seen_keys = set()
        total = 0
        for obligation_id, amount, key in allocations:
            if not isinstance(obligation_id, UUID) or type(amount) is not int or amount <= 0:
                raise ChequeClearingError("Each allocation requires an obligation UUID and positive integer amount.")
            if not key or len(key) > 120 or key in seen_keys:
                raise ChequeClearingError("Each allocation needs a unique stable idempotency key.")
            if obligation_id in seen_obligations:
                raise ChequeClearingError("Use one combined allocation per invoice in a cheque split.")
            normalized.append((obligation_id, amount, key))
            seen_obligations.add(obligation_id)
            seen_keys.add(key)
            total += amount

        cur = connection.cursor()
        cur.execute("SELECT ledger_id FROM sana_cheque WHERE id=%s", (str(cheque_id),))
        cheque_ref = cur.fetchone()
        if cheque_ref is None:
            raise ChequeClearingError("Cheque does not exist.")
        ledger_id = UUID(str(cheque_ref[0]))
        cur.execute("SELECT status,base_currency FROM sana_ledger WHERE id=%s FOR UPDATE",
                    (str(ledger_id),))
        ledger = cur.fetchone()
        if ledger is None or ledger[0] != "open":
            raise ChequeClearingError("An open ledger is required to clear a cheque.")
        base_currency = str(ledger[1]).strip().upper()

        cur.execute("""SELECT ledger_id,amount_minor,currency,status,current_holder_type,
                              received_from_party_id,deposit_financial_account_id
                       FROM sana_cheque WHERE id=%s FOR UPDATE""", (str(cheque_id),))
        cheque = cur.fetchone()
        if cheque is None or str(cheque[0]) != str(ledger_id):
            raise ChequeClearingError("Cheque could not be locked in its original ledger.")
        amount_minor, currency, status, holder_type, received_from, deposited_bank = (
            int(cheque[1]), str(cheque[2]).strip().upper(), cheque[3], cheque[4], cheque[5], cheque[6])
        if status not in ("deposited", "cleared") or holder_type != "bank":
            raise ChequeClearingError("Only a cheque deposited at the bank can be cleared.")
        if deposited_bank is None or str(deposited_bank) != str(bank_financial_account_id):
            raise ChequeClearingError("Clearing bank account must match the recorded deposit account.")
        if received_from is None:
            raise ChequeClearingError("Cheque must identify its customer before receivable allocation.")
        if currency != base_currency:
            raise ChequeClearingError("This split-clearing path currently supports ledger base-currency cheques only.")
        if total > amount_minor or base_amount_minor != amount_minor:
            raise ChequeClearingError("Invoice allocations cannot exceed the full base-currency cheque amount.")
        residual = amount_minor - total
        if residual and (not advance_idempotency_key or len(advance_idempotency_key) > 120):
            raise ChequeClearingError("An idempotency key is required for the residual customer advance.")
        cur.execute("""SELECT account_id FROM sana_ledger_account_mapping
                       WHERE ledger_id=%s AND mapping_code='accounts_receivable'""",
                    (str(ledger_id),))
        mapped_ar = cur.fetchone()
        if mapped_ar is None or str(mapped_ar[0]) != str(receivables_control_account_id):
            raise ChequeClearingError("The cash counter-account must be this ledger's mapped receivables control account.")
        advance_account_id = None
        if residual:
            cur.execute("""SELECT account_id FROM sana_ledger_account_mapping
                           WHERE ledger_id=%s AND mapping_code='customer_advances'""",
                        (str(ledger_id),))
            mapped_advance = cur.fetchone()
            if mapped_advance is None:
                raise ChequeClearingError("Customer advances liability mapping is required for cheque residuals.")
            advance_account_id = UUID(str(mapped_advance[0]))
            if advance_account_id == receivables_control_account_id:
                raise ChequeClearingError("Customer advances and receivables must use different GL accounts.")

        for obligation_id, allocated, _ in normalized:
            cur.execute("""SELECT ledger_id,party_id,direction,currency,amount_minor,
                                  settled_minor,status,base_currency,open_base_carrying_minor
                           FROM sana_obligation WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(obligation_id), str(ledger_id)))
            obligation = cur.fetchone()
            if obligation is None:
                raise ChequeClearingError("Every invoice must belong to the cheque ledger.")
            if str(obligation[1]) != str(received_from) or obligation[2] != "receivable":
                raise ChequeClearingError("All invoices must be receivables for the cheque's customer.")
            if str(obligation[3]).strip().upper() != currency:
                raise ChequeClearingError("Cheque and invoice currencies must match.")
            if obligation[6] not in ("open", "partially_settled"):
                raise ChequeClearingError("Only open or partially settled invoices can be allocated.")
            if allocated > int(obligation[4]) - int(obligation[5]):
                raise ChequeClearingError("An allocation exceeds its invoice's outstanding amount.")
            if str(obligation[7]).strip().upper() != base_currency or obligation[8] is None:
                raise ChequeClearingError("Invoice has no valid base-currency carrying snapshot.")

        if status == "cleared":
            cur.execute("""SELECT id FROM sana_cash_transaction
                           WHERE ledger_id=%s AND idempotency_key=%s
                             AND source_module='treasury' AND source_type='cheque_clearing'
                             AND source_id=%s""",
                        (str(ledger_id), cash_idempotency_key, str(cheque_id)))
            cash_row = cur.fetchone()
            if cash_row is None:
                raise ChequeClearingError("Cleared cheque has no matching confirmed bank receipt.")
            cash_id_existing = UUID(str(cash_row[0]))
            for obligation_id, allocated, key in normalized:
                cur.execute("""SELECT id,cash_transaction_id,obligation_id,allocated_minor
                               FROM sana_settlement_allocation
                               WHERE ledger_id=%s AND idempotency_key=%s""",
                            (str(ledger_id), key))
                row = cur.fetchone()
                if (row is None or str(row[1]) != str(cash_id_existing)
                    or str(row[2]) != str(obligation_id) or int(row[3]) != allocated):
                    raise ChequeClearingError("Cleared cheque is missing an exact split allocation; reconcile manually.")

        cash_item = CashTransaction(
            ledger_id=ledger_id, financial_account_id=bank_financial_account_id,
            counter_account_id=receivables_control_account_id,
            fiscal_period_id=fiscal_period_id, direction="I",
            amount_minor=amount_minor, base_amount_minor=base_amount_minor,
            currency=currency, effective_date=effective_date,
            description=f"Cleared customer cheque {cheque_id}",
            idempotency_key=cash_idempotency_key, source_module="treasury",
            source_type="cheque_clearing", source_id=cheque_id,
            counterparty_party_id=UUID(str(received_from)), created_by=created_by,
            memo=memo, exchange_rate=exchange_rate,
            counter_account_splits=(
                ((receivables_control_account_id, total, total, UUID(str(received_from))),)
                + (((advance_account_id, residual, residual, UUID(str(received_from))),) if residual else ())
            ),
        )
        cash_id, journal_id = self._cash.record(cash_item, connection=connection)
        allocation_ids = []
        for obligation_id, allocated, key in normalized:
            allocation_ids.append(self._settlements.allocate_cash(
                ledger_id=ledger_id, cash_transaction_id=cash_id,
                obligation_id=obligation_id, allocated_minor=allocated,
                idempotency_key=key, created_by=created_by, connection=connection,
            ))
        advance_id = None
        if residual:
            cur.execute("""SELECT id,cash_transaction_id,party_id,currency,amount_minor,effective_date
                           FROM sana_customer_advance
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id), advance_idempotency_key))
            prior_advance = cur.fetchone()
            if prior_advance is not None:
                expected = (str(cash_id), str(received_from), currency, residual, effective_date)
                actual = (str(prior_advance[1]), str(prior_advance[2]),
                          str(prior_advance[3]).strip().upper(), int(prior_advance[4]), prior_advance[5])
                if actual != expected:
                    raise ChequeClearingError("Advance idempotency key was used for different cheque residual data.")
                if status == "deposited":
                    raise ChequeClearingError("Unexpected pre-existing advance for a cheque not yet marked cleared.")
                advance_id = UUID(str(prior_advance[0]))
            else:
                if status == "cleared":
                    raise ChequeClearingError("Cleared cheque is missing its customer-advance record; reconcile manually.")
                cur.execute("""INSERT INTO sana_customer_advance
                    (ledger_id,party_id,cash_transaction_id,receipt_journal_id,currency,
                     amount_minor,base_currency,amount_base_minor,effective_date,idempotency_key,created_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (str(ledger_id), str(received_from), str(cash_id), str(journal_id),
                     currency, residual, base_currency, residual, effective_date,
                     advance_idempotency_key, str(created_by) if created_by else None))
                created_advance = cur.fetchone()
                if created_advance is None:
                    raise ChequeClearingError("Residual customer advance could not be recorded.")
                advance_id = UUID(str(created_advance[0]))
        if status == "deposited":
            self._treasury.change_custody(
                cheque_id=cheque_id, new_holder_type="bank", event_type="cleared",
                reference_no=str(cash_id),
                notes="Bank confirmed cheque clearing; one bank receipt allocated across invoices and any residual recorded as customer advance.",
                actor_user_id=created_by, connection=connection,
            )
        return cash_id, journal_id, tuple(allocation_ids), advance_id

