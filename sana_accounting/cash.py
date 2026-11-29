"""Atomic cash/bank receipt and payment with double-entry journal posting."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional
from uuid import UUID

class CashTransactionError(ValueError):
    """Cash/bank transaction violates a treasury or accounting rule."""

@dataclass(frozen=True)
class CashTransaction:
    ledger_id: UUID
    financial_account_id: UUID
    counter_account_id: UUID
    fiscal_period_id: UUID
    direction: str
    amount_minor: int
    base_amount_minor: int
    currency: str
    effective_date: date
    description: str
    idempotency_key: str
    source_module: str = "treasury"
    source_type: Optional[str] = None
    source_id: Optional[UUID] = None
    counterparty_party_id: Optional[UUID] = None
    created_by: Optional[UUID] = None
    memo: Optional[str] = None
    exchange_rate: Optional[str] = None
    # Optional incoming receipt credits: (account_id, amount_minor, base_amount_minor, party_id).
    counter_account_splits: Optional[tuple[tuple[UUID, int, int, Optional[UUID]], ...]] = None

class CashTransactionService:
    """Create a confirmed cash transaction and posted GL journal atomically."""
    def __init__(self, connection_factory: Callable[[], object]):
        self._connection_factory = connection_factory

    def record(self, item: CashTransaction, *, connection=None) -> tuple[UUID, UUID]:
        """Record a cash movement; an optional caller connection enables atomic workflows."""
        if item.direction not in ("I", "O"):
            raise CashTransactionError("Direction must be I (receipt) or O (payment).")
        for label, amount in (("amount", item.amount_minor), ("base amount", item.base_amount_minor)):
            if type(amount) is not int or amount <= 0:
                raise CashTransactionError(f"{label} must be a positive integer.")
        if len(item.currency) != 3 or not item.description.strip():
            raise CashTransactionError("Currency and description are required.")
        if not item.idempotency_key or len(item.idempotency_key) > 120:
            raise CashTransactionError("A stable idempotency key is required.")
        if item.exchange_rate is not None:
            if isinstance(item.exchange_rate, (bool, float)):
                raise CashTransactionError("Exchange rate must not use floating-point input.")
            try:
                explicit_rate = Decimal(str(item.exchange_rate))
            except (InvalidOperation, TypeError, ValueError):
                raise CashTransactionError("Exchange rate must be a valid decimal.") from None
            if not explicit_rate.is_finite() or explicit_rate <= 0:
                raise CashTransactionError("Exchange rate must be positive and finite.")
        if item.counter_account_splits is not None:
            if item.direction != "I" or not item.counter_account_splits:
                raise CashTransactionError("Counter-account splits are supported only for incoming receipts.")
            if (sum(x[1] for x in item.counter_account_splits) != item.amount_minor
                or sum(x[2] for x in item.counter_account_splits) != item.base_amount_minor):
                raise CashTransactionError("Receipt counter-account splits must equal the full transaction and base amounts.")
            if any(type(x[1]) is not int or x[1] <= 0 or type(x[2]) is not int or x[2] <= 0
                   for x in item.counter_account_splits):
                raise CashTransactionError("Every counter-account split must have positive integer amounts.")
        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        return self._record_on_connection(item, conn, owns_connection)

    def _record_on_connection(self, item: CashTransaction, conn, owns_connection: bool) -> tuple[UUID, UUID]:
        if item.direction not in ("I", "O"):
            raise CashTransactionError("Direction must be I (receipt) or O (payment).")
        for label, amount in (("amount", item.amount_minor), ("base amount", item.base_amount_minor)):
            if type(amount) is not int or amount <= 0:
                raise CashTransactionError(f"{label} must be a positive integer.")
        if len(item.currency) != 3 or not item.description.strip():
            raise CashTransactionError("Currency and description are required.")
        if not item.idempotency_key or len(item.idempotency_key) > 120:
            raise CashTransactionError("A stable idempotency key is required.")
        if item.counter_account_splits is not None:
            if item.direction != "I" or not item.counter_account_splits:
                raise CashTransactionError("Counter-account splits are supported only for incoming receipts.")
            if (sum(x[1] for x in item.counter_account_splits) != item.amount_minor
                or sum(x[2] for x in item.counter_account_splits) != item.base_amount_minor):
                raise CashTransactionError("Receipt counter-account splits must equal the full transaction and base amounts.")
            if any(type(x[1]) is not int or x[1] <= 0 or type(x[2]) is not int or x[2] <= 0
                   for x in item.counter_account_splits):
                raise CashTransactionError("Every counter-account split must have positive integer amounts.")
        try:
            cur = conn.cursor()
            cur.execute("SELECT status,base_currency FROM sana_ledger WHERE id=%s FOR UPDATE", (str(item.ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[0] != "open":
                raise CashTransactionError("An open ledger is required.")
            base_currency = str(ledger[1]).strip().upper()
            if item.currency.upper() == base_currency and item.base_amount_minor != item.amount_minor:
                raise CashTransactionError("Base-currency transactions must have equal transaction and base amounts.")
            cur.execute("""SELECT gl_account_id,currency,is_active FROM sana_financial_account
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(item.financial_account_id), str(item.ledger_id)))
            financial = cur.fetchone()
            if financial is None or not financial[2]:
                raise CashTransactionError("An active financial account in this ledger is required.")
            cash_gl_id, cash_currency = str(financial[0]), str(financial[1]).strip().upper()
            cur.execute("""SELECT id FROM sana_account WHERE id=%s AND ledger_id=%s AND is_active=true""",
                        (cash_gl_id, str(item.ledger_id)))
            if cur.fetchone() is None:
                raise CashTransactionError("Financial account GL mapping must be active in the same ledger.")
            if cash_currency != item.currency.upper():
                raise CashTransactionError("Currency must match the financial account.")
            split_accounts = ({str(x[0]) for x in item.counter_account_splits}
                              if item.counter_account_splits is not None else {str(item.counter_account_id)})
            cur.execute("""SELECT id FROM sana_account WHERE ledger_id=%s AND is_active=true AND id::text=ANY(%s)""",
                        (str(item.ledger_id), list(split_accounts)))
            if {str(x[0]) for x in cur.fetchall()} != split_accounts:
                raise CashTransactionError("Every counter-account split must be active in this ledger.")
            if item.counterparty_party_id:
                cur.execute("""SELECT 1 FROM sana_party p
                               JOIN sana_ledger l ON l.business_instance_id=p.business_instance_id
                               WHERE p.id=%s AND l.id=%s AND p.is_active=true""",
                            (str(item.counterparty_party_id), str(item.ledger_id)))
                if cur.fetchone() is None:
                    raise CashTransactionError("Counterparty must be active and belong to this business instance.")
            cur.execute("""SELECT id,journal_id,financial_account_id,direction,amount_minor,currency,effective_date,
                                  counterparty_party_id,source_module,source_type,source_id,memo
                           FROM sana_cash_transaction
                           WHERE ledger_id=%s AND idempotency_key=%s""",
                        (str(item.ledger_id), item.idempotency_key))
            existing = cur.fetchone()
            if existing:
                same = (str(existing[2]) == str(item.financial_account_id)
                        and existing[3] == item.direction
                        and int(existing[4]) == item.amount_minor
                        and str(existing[5]).strip().upper() == item.currency.upper()
                        and existing[6] == item.effective_date
                        and (str(existing[7]) if existing[7] else None) ==
                            (str(item.counterparty_party_id) if item.counterparty_party_id else None)
                        and str(existing[8]) == item.source_module
                        and existing[9] == item.source_type
                        and (str(existing[10]) if existing[10] else None) ==
                            (str(item.source_id) if item.source_id else None)
                        and existing[11] == item.memo)
                if not same:
                    raise CashTransactionError("Idempotency key was already used for a different cash transaction.")
                if existing[1] is None:
                    raise CashTransactionError("Existing transaction has no journal; reconcile it manually.")
                cur.execute("SELECT description,fiscal_period_id FROM sana_journal WHERE id=%s", (str(existing[1]),))
                journal = cur.fetchone()
                if (journal is None or journal[0] != item.description
                    or str(journal[1]) != str(item.fiscal_period_id)):
                    raise CashTransactionError("Idempotency key does not match the original transaction description.")
                if item.counter_account_splits is None:
                    cur.execute("""SELECT 1 FROM sana_journal_line
                                   WHERE journal_id=%s AND account_id=%s""",
                                (str(existing[1]), str(item.counter_account_id)))
                    if cur.fetchone() is None:
                        raise CashTransactionError("Idempotency key does not match the original counter-account.")
                else:
                    cur.execute("""SELECT account_id,party_id,currency,credit_minor,base_credit_minor
                                   FROM sana_journal_line WHERE journal_id=%s
                                   AND credit_minor>0 ORDER BY line_no""", (str(existing[1]),))
                    actual_splits = [(str(r[0]), str(r[1]) if r[1] else None,
                                      str(r[2]).strip().upper(), int(r[3]), int(r[4]))
                                     for r in cur.fetchall()]
                    expected_splits = [(str(a), str(p) if p else None, item.currency.upper(), int(v), int(b))
                                        for a,v,b,p in item.counter_account_splits]
                    if actual_splits != expected_splits:
                        raise CashTransactionError("Idempotency key does not match the original receipt split lines.")
                cur.execute("""SELECT COALESCE(SUM(base_debit_minor),0)
                               FROM sana_journal_line WHERE journal_id=%s""", (str(existing[1]),))
                if int(cur.fetchone()[0]) != item.base_amount_minor:
                    raise CashTransactionError("Idempotency key does not match the original base-currency amount.")
                if item.exchange_rate is not None:
                    cur.execute("SELECT DISTINCT exchange_rate FROM sana_journal_line WHERE journal_id=%s",
                                (str(existing[1]),))
                    stored_rates = {Decimal(str(row[0])) for row in cur.fetchall()}
                    if stored_rates != {Decimal(str(item.exchange_rate))}:
                        raise CashTransactionError("Idempotency key does not match the approved exchange-rate snapshot.")
                if owns_connection:
                    conn.commit()
                return UUID(str(existing[0])), UUID(str(existing[1]))
            cur.execute("""SELECT id FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s AND status='open'
                           AND %s BETWEEN starts_on AND ends_on FOR UPDATE""",
                        (str(item.fiscal_period_id), str(item.ledger_id), item.effective_date))
            if cur.fetchone() is None:
                raise CashTransactionError("An open fiscal period covering the date is required.")
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(item.ledger_id),))
            journal_no = int(cur.fetchone()[0])
            cur.execute("""INSERT INTO sana_cash_transaction
                (ledger_id,financial_account_id,direction,amount_minor,currency,effective_date,
                 counterparty_party_id,source_module,source_type,source_id,status,idempotency_key,memo,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'recorded',%s,%s,%s) RETURNING id""",
                (str(item.ledger_id),str(item.financial_account_id),item.direction,item.amount_minor,
                 item.currency.upper(),item.effective_date,
                 str(item.counterparty_party_id) if item.counterparty_party_id else None,
                 item.source_module,item.source_type,str(item.source_id) if item.source_id else None,
                 item.idempotency_key,item.memo,str(item.created_by) if item.created_by else None))
            transaction_id = UUID(str(cur.fetchone()[0]))
            cur.execute("""INSERT INTO sana_journal
                (ledger_id,fiscal_period_id,journal_no,journal_date,source_module,source_type,
                 source_id,description,status,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,'treasury','cash_transaction',%s,%s,'draft',%s,%s) RETURNING id""",
                (str(item.ledger_id),str(item.fiscal_period_id),journal_no,item.effective_date,
                 str(transaction_id),item.description,"cash:"+item.idempotency_key,
                 str(item.created_by) if item.created_by else None))
            journal_id = UUID(str(cur.fetchone()[0]))
            if item.direction == "I":
                debit_line = (cash_gl_id,item.amount_minor,0,item.base_amount_minor,0,"Cash/bank receipt",None)
                if item.counter_account_splits is None:
                    credit_lines = ((str(item.counter_account_id),0,item.amount_minor,0,item.base_amount_minor,item.description,
                                     str(item.counterparty_party_id) if item.counterparty_party_id else None),)
                else:
                    credit_lines = tuple((str(account),0,amount,0,base_amount,item.description,
                                          str(party) if party else None)
                                         for account,amount,base_amount,party in item.counter_account_splits)
                lines = (debit_line,) + credit_lines
            else:
                lines = ((cash_gl_id,0,item.amount_minor,0,item.base_amount_minor,"Cash/bank payment",None),
                         (str(item.counter_account_id),item.amount_minor,0,item.base_amount_minor,0,item.description,
                          str(item.counterparty_party_id) if item.counterparty_party_id else None))
            rate = (format(Decimal(str(item.exchange_rate)), ".12f") if item.exchange_rate is not None
                    else format(Decimal(item.base_amount_minor) / Decimal(item.amount_minor), ".10f"))
            for n,(account_id,debit,credit,base_debit,base_credit,memo,party_id) in enumerate(lines,1):
                cur.execute("""INSERT INTO sana_journal_line
                    (journal_id,line_no,account_id,party_id,currency,debit_minor,credit_minor,
                     base_debit_minor,base_credit_minor,exchange_rate,memo)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (str(journal_id),n,account_id,party_id,item.currency.upper(),debit,credit,
                     base_debit,base_credit,rate,memo))
            cur.execute("""UPDATE sana_journal SET status='posted',posted_by=%s,posted_at=now()
                           WHERE id=%s AND status='draft'""",
                        (str(item.created_by) if item.created_by else None,str(journal_id)))
            if cur.rowcount != 1:
                raise CashTransactionError("Journal could not be posted.")
            cur.execute("""UPDATE sana_cash_transaction SET status='confirmed',journal_id=%s
                           WHERE id=%s AND status='recorded'""",(str(journal_id),str(transaction_id)))
            if cur.rowcount != 1:
                raise CashTransactionError("Cash transaction could not be confirmed.")
            if owns_connection:
                conn.commit()
            return transaction_id,journal_id
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
