"""Atomic period-end valuation of open foreign-currency obligations and customer advances."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Callable, Mapping, Optional
from uuid import UUID, uuid4

from .fx_settlements import FXSettlementError, OpenItemRevaluation, calculate_open_item_revaluation
from .posting import JournalLine, JournalPostingService

class FXRevaluationError(ValueError):
    """A period-end FX revaluation cannot be safely recorded."""

@dataclass(frozen=True)
class FXRevaluationResult:
    run_id: UUID
    journal_id: Optional[UUID]
    item_count: int
    total_unrealized_gain_minor: int
    total_unrealized_loss_minor: int

class FXRevaluationService:
    """Revalue every open foreign-currency obligation once for a ledger/date.

    The original invoice snapshot is never rewritten. Each run stores the
    previous carrying value, approved closing rate and new base carrying value.
    The obligation's open base carrying balance advances only through the
    append-only revaluation-item trigger.
    """
    ROUNDING = {"ROUND_HALF_UP": "half_up", "ROUND_HALF_EVEN": "half_even", "ROUND_DOWN": "down"}

    def __init__(self, connection_factory: Callable[[], object],
                 journal_service: JournalPostingService):
        self._connection_factory = connection_factory
        self._journals = journal_service

    def revalue(self, *, ledger_id: UUID, fiscal_period_id: UUID, as_of_date: date,
                closing_rate_ids: Mapping[str, UUID], rounding_mode: str,
                idempotency_key: str, created_by: Optional[UUID] = None,
                connection=None) -> FXRevaluationResult:
        if not isinstance(as_of_date, date):
            raise FXRevaluationError("A valid revaluation date is required.")
        if rounding_mode not in self.ROUNDING:
            raise FXRevaluationError("An explicit supported rounding mode is required.")
        if not idempotency_key or len(idempotency_key) > 105:
            raise FXRevaluationError("A stable revaluation idempotency key of at most 105 characters is required.")
        if not isinstance(closing_rate_ids, Mapping):
            raise FXRevaluationError("Closing rate IDs must be supplied by currency code.")
        normalized_rates = {}
        for code, rate_id in closing_rate_ids.items():
            normalized = str(code).strip().upper()
            if len(normalized) != 3 or not isinstance(rate_id, UUID):
                raise FXRevaluationError("Each closing rate must map a three-letter currency to an exchange-rate ID.")
            normalized_rates[normalized] = rate_id

        owns_connection = connection is None
        conn = connection if connection is not None else self._connection_factory()
        try:
            cur = conn.cursor()
            # Serialize runs and idempotent replays in the global order:
            # fiscal period first, then ledger.
            cur.execute("""SELECT status,starts_on,ends_on FROM sana_fiscal_period
                           WHERE id=%s AND ledger_id=%s FOR UPDATE""",
                        (str(fiscal_period_id),str(ledger_id)))
            period = cur.fetchone()
            if period is None or period[0] != "open" or not period[1] <= as_of_date <= period[2]:
                raise FXRevaluationError("An open fiscal period covering the revaluation date is required.")
            cur.execute("""SELECT base_currency,business_instance_id,status
                           FROM sana_ledger WHERE id=%s FOR UPDATE""",(str(ledger_id),))
            ledger = cur.fetchone()
            if ledger is None or ledger[2] != "open":
                raise FXRevaluationError("An open ledger is required.")
            base_currency = str(ledger[0]).strip().upper()
            business_id = UUID(str(ledger[1]))

            cur.execute("""SELECT id,journal_id,base_currency,fiscal_period_id,as_of_date,rounding_mode
                           FROM sana_fx_revaluation_run
                           WHERE ledger_id=%s AND idempotency_key=%s FOR UPDATE""",
                        (str(ledger_id), idempotency_key))
            prior = cur.fetchone()
            if prior:
                if (str(prior[3]) != str(fiscal_period_id) or prior[4] != as_of_date
                    or prior[5] != rounding_mode or str(prior[2]).strip().upper()!=base_currency):
                    raise FXRevaluationError("Idempotency key was already used for a different revaluation run.")
                cur.execute("""SELECT currency,rate_id FROM sana_fx_revaluation_item WHERE run_id=%s
                               UNION ALL
                               SELECT currency,rate_id FROM sana_customer_advance_fx_revaluation_item WHERE run_id=%s
                               ORDER BY currency""", (str(prior[0]),str(prior[0])))
                stored_rates = {str(row[0]).strip().upper(): UUID(str(row[1])) for row in cur.fetchall()}
                if any(normalized_rates.get(code) != rate_id for code, rate_id in stored_rates.items()):
                    raise FXRevaluationError("Idempotency key does not match the original closing-rate snapshots.")
                cur.execute("""SELECT
                                 (SELECT COUNT(*) FROM sana_fx_revaluation_item WHERE run_id=%s)
                                 +(SELECT COUNT(*) FROM sana_customer_advance_fx_revaluation_item WHERE run_id=%s),
                                 (SELECT COALESCE(SUM(unrealized_gain_minor),0) FROM sana_fx_revaluation_item WHERE run_id=%s)
                                 +(SELECT COALESCE(SUM(unrealized_gain_minor),0) FROM sana_customer_advance_fx_revaluation_item WHERE run_id=%s),
                                 (SELECT COALESCE(SUM(unrealized_loss_minor),0) FROM sana_fx_revaluation_item WHERE run_id=%s)
                                 +(SELECT COALESCE(SUM(unrealized_loss_minor),0) FROM sana_customer_advance_fx_revaluation_item WHERE run_id=%s)""",
                            (str(prior[0]),str(prior[0]),str(prior[0]),str(prior[0]),str(prior[0]),str(prior[0])))
                totals = cur.fetchone()
                if prior[1]:
                    cur.execute("""SELECT ledger_id,status,source_type,source_id,fiscal_period_id,journal_date
                                   FROM sana_journal WHERE id=%s""",(str(prior[1]),))
                    header=cur.fetchone()
                    if (header is None or str(header[0])!=str(ledger_id) or header[1]!="posted"
                        or header[2]!="fx_revaluation" or str(header[3])!=str(prior[0])
                        or str(header[4])!=str(fiscal_period_id) or header[5]!=as_of_date):
                        raise FXRevaluationError("Stored revaluation journal provenance does not match the immutable run.")
                if owns_connection:
                    conn.commit()
                return FXRevaluationResult(UUID(str(prior[0])),
                    UUID(str(prior[1])) if prior[1] else None, int(totals[0]),
                    int(totals[1]), int(totals[2]))

            # A date may be revalued again only after its previous run has
            # been explicitly reversed. The ledger row above serializes this check.
            cur.execute("""SELECT r.id
                           FROM sana_fx_revaluation_run r
                           LEFT JOIN sana_fx_revaluation_reversal x ON x.original_run_id=r.id
                           WHERE r.ledger_id=%s AND r.as_of_date=%s
                             AND (x.id IS NULL OR x.reversal_date>r.as_of_date)
                           FOR UPDATE OF r""",
                        (str(ledger_id), as_of_date))
            active_run = cur.fetchone()
            if active_run:
                raise FXRevaluationError(
                    "An active revaluation already exists for this ledger and date; reverse it before recalculating."
                )

            # Customer advance application locks advance before receivable; pre-lock
            # all revaluable advances before obligations to preserve that order.
            cur.execute("""SELECT a.id
                           FROM sana_customer_advance a
                           WHERE a.ledger_id=%s AND a.currency<>%s
                             AND a.amount_minor>COALESCE((
                               SELECT SUM(ap.amount_minor) FROM sana_customer_advance_fx_application ap
                               WHERE ap.advance_id=a.id
                             ),0)-COALESCE((
                               SELECT SUM(rv.amount_minor) FROM sana_customer_advance_fx_application_reversal rv
                               WHERE rv.advance_id=a.id
                             ),0)
                           ORDER BY a.currency,a.id FOR UPDATE OF a""",
                        (str(ledger_id),base_currency))
            cur.fetchall()

            cur.execute("""SELECT o.id,o.party_id,o.direction,o.currency,
                                  o.amount_minor-o.settled_minor,o.open_base_carrying_minor,
                                  o.currency_minor_unit_digits,o.base_currency_minor_unit_digits
                           FROM sana_obligation o
                           WHERE o.ledger_id=%s AND o.status IN ('open','partially_settled')
                             AND o.currency<>%s AND o.amount_minor>o.settled_minor
                           ORDER BY o.currency,o.id FOR UPDATE""",
                        (str(ledger_id), base_currency))
            obligations = cur.fetchall()
            calculations = []
            for row in obligations:
                obligation_id, party_id, direction, currency, outstanding, carrying, currency_digits, base_digits = row
                currency = str(currency).strip().upper()
                if currency not in normalized_rates:
                    raise FXRevaluationError(f"An approved closing rate ID is required for {currency}.")
                if carrying is None or currency_digits is None or base_digits is None:
                    raise FXRevaluationError(
                        f"Open {currency} obligation {obligation_id} has no complete FX carrying snapshot; resolve its opening valuation first."
                    )
                rate_id = normalized_rates[currency]
                cur.execute("""SELECT rate FROM sana_exchange_rate
                               WHERE id=%s AND business_instance_id=%s
                                 AND base_currency=%s AND quote_currency=%s
                                 AND status='approved'
                                 AND effective_at < (%s + INTERVAL '1 day')""",
                            (str(rate_id),str(business_id),currency,base_currency,as_of_date))
                rate_row = cur.fetchone()
                if rate_row is None:
                    raise FXRevaluationError(f"Closing rate for {currency} is not approved and effective on {as_of_date}.")
                rate = Decimal(str(rate_row[0]))
                try:
                    calc = calculate_open_item_revaluation(
                        direction=direction, obligation_currency=currency,
                        base_currency=base_currency, outstanding_minor=int(outstanding),
                        carrying_base_minor=int(carrying),
                        obligation_minor_digits=int(currency_digits),
                        base_minor_digits=int(base_digits),
                        closing_base_rate=rate, rounding=self.ROUNDING[rounding_mode],
                    )
                except (FXSettlementError, TypeError, ValueError) as exc:
                    raise FXRevaluationError(str(exc)) from exc
                calculations.append((UUID(str(obligation_id)), UUID(str(party_id)),
                                     direction, currency, rate_id, rate, calc))

            # Customer advances are foreign-currency monetary liabilities.
            # Their open native and base carrying balances join this same run.
            cur.execute("""SELECT a.id,a.party_id,a.currency,
                                  a.amount_minor-COALESCE(x.applied_minor,0),
                                  a.open_base_carrying_minor,
                                  a.currency_minor_unit_digits,a.base_currency_minor_unit_digits
                           FROM sana_customer_advance a
                           LEFT JOIN LATERAL (
                             SELECT
                               COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application
                                         WHERE advance_id=a.id),0)
                               - COALESCE((SELECT SUM(amount_minor) FROM sana_customer_advance_fx_application_reversal
                                           WHERE advance_id=a.id),0) AS applied_minor
                           ) x ON TRUE
                           WHERE a.ledger_id=%s AND a.currency<>%s
                             AND a.amount_minor>COALESCE(x.applied_minor,0)
                           ORDER BY a.currency,a.id FOR UPDATE OF a""",
                        (str(ledger_id),base_currency))
            advances = cur.fetchall()
            advance_calculations = []
            for row in advances:
                advance_id, party_id, currency, outstanding, carrying, currency_digits, base_digits = row
                currency = str(currency).strip().upper()
                if currency not in normalized_rates:
                    raise FXRevaluationError(f"An approved closing rate ID is required for customer advance currency {currency}.")
                if carrying is None or currency_digits is None or base_digits is None:
                    raise FXRevaluationError(f"Open customer advance {advance_id} has no complete FX carrying snapshot.")
                rate_id = normalized_rates[currency]
                cur.execute("""SELECT rate FROM sana_exchange_rate
                               WHERE id=%s AND business_instance_id=%s
                                 AND base_currency=%s AND quote_currency=%s
                                 AND status='approved'
                                 AND effective_at < (%s + INTERVAL '1 day')""",
                            (str(rate_id),str(business_id),currency,base_currency,as_of_date))
                rate_row = cur.fetchone()
                if rate_row is None:
                    raise FXRevaluationError(f"Closing rate for {currency} is not approved and effective on {as_of_date}.")
                rate = Decimal(str(rate_row[0]))
                try:
                    calc = calculate_open_item_revaluation(
                        direction="payable", obligation_currency=currency,
                        base_currency=base_currency, outstanding_minor=int(outstanding),
                        carrying_base_minor=int(carrying),
                        obligation_minor_digits=int(currency_digits),
                        base_minor_digits=int(base_digits),
                        closing_base_rate=rate, rounding=self.ROUNDING[rounding_mode],
                    )
                except (FXSettlementError, TypeError, ValueError) as exc:
                    raise FXRevaluationError(str(exc)) from exc
                advance_calculations.append((UUID(str(advance_id)),UUID(str(party_id)),
                                             currency,rate_id,rate,calc))

            required = set()
            for _, _, direction, _, _, _, calc in calculations:
                required.add("accounts_receivable" if direction == "receivable" else "accounts_payable")
                if calc.unrealized_gain_minor:
                    required.add("fx_unrealized_gain")
                if calc.unrealized_loss_minor:
                    required.add("fx_unrealized_loss")
            if advance_calculations:
                required.add("customer_advances")
            for _, _, _, _, _, calc in advance_calculations:
                if calc.unrealized_gain_minor:
                    required.add("fx_unrealized_gain")
                if calc.unrealized_loss_minor:
                    required.add("fx_unrealized_loss")
            mappings = {}
            if required:
                cur.execute("""SELECT mapping_code,account_id FROM sana_ledger_account_mapping
                               WHERE ledger_id=%s AND mapping_code=ANY(%s)""",
                            (str(ledger_id), sorted(required)))
                mappings = {row[0]: UUID(str(row[1])) for row in cur.fetchall()}
                if set(mappings) != required:
                    raise FXRevaluationError("Missing ledger account mappings: "+
                                             ", ".join(sorted(required-set(mappings))))

            journal_id = None
            journal_lines = []
            for _, party_id, direction, _, _, _, calc in calculations:
                gain = calc.unrealized_gain_minor
                loss = calc.unrealized_loss_minor
                if not gain and not loss:
                    continue
                control = mappings["accounts_receivable" if direction == "receivable" else "accounts_payable"]
                if gain:
                    journal_lines.extend((
                        JournalLine(account_id=control, party_id=party_id, currency=base_currency,
                                    debit_minor=gain, base_debit_minor=gain, exchange_rate="1",
                                    memo="Increase open-item base carrying value"),
                        JournalLine(account_id=mappings["fx_unrealized_gain"], currency=base_currency,
                                    credit_minor=gain, base_credit_minor=gain, exchange_rate="1",
                                    memo="Unrealized FX gain"),
                    ))
                if loss:
                    journal_lines.extend((
                        JournalLine(account_id=mappings["fx_unrealized_loss"], currency=base_currency,
                                    debit_minor=loss, base_debit_minor=loss, exchange_rate="1",
                                    memo="Unrealized FX loss"),
                        JournalLine(account_id=control, party_id=party_id, currency=base_currency,
                                    credit_minor=loss, base_credit_minor=loss, exchange_rate="1",
                                    memo="Decrease open-item base carrying value"),
                    ))

            for _, party_id, _, _, _, calc in advance_calculations:
                gain = calc.unrealized_gain_minor
                loss = calc.unrealized_loss_minor
                if not gain and not loss:
                    continue
                control = mappings["customer_advances"]
                if gain:
                    journal_lines.extend((
                        JournalLine(account_id=control,party_id=party_id,currency=base_currency,
                                    debit_minor=gain,base_debit_minor=gain,exchange_rate="1",
                                    memo="Decrease customer advance liability carrying value"),
                        JournalLine(account_id=mappings["fx_unrealized_gain"],currency=base_currency,
                                    credit_minor=gain,base_credit_minor=gain,exchange_rate="1",
                                    memo="Unrealized FX gain on customer advance"),
                    ))
                if loss:
                    journal_lines.extend((
                        JournalLine(account_id=mappings["fx_unrealized_loss"],currency=base_currency,
                                    debit_minor=loss,base_debit_minor=loss,exchange_rate="1",
                                    memo="Unrealized FX loss on customer advance"),
                        JournalLine(account_id=control,party_id=party_id,currency=base_currency,
                                    credit_minor=loss,base_credit_minor=loss,exchange_rate="1",
                                    memo="Increase customer advance liability carrying value"),
                    ))

            run_id = uuid4()
            if journal_lines:
                cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                            (str(ledger_id),))
                journal_no = int(cur.fetchone()[0])
                journal_id = self._journals.post(
                    ledger_id=ledger_id, fiscal_period_id=fiscal_period_id,
                    journal_no=journal_no, journal_date=as_of_date,
                    source_module="accounting", source_type="fx_revaluation", source_id=run_id,
                    description=f"Period-end FX revaluation {as_of_date}",
                    lines=journal_lines, idempotency_key="fx-revaluation:"+idempotency_key,
                    created_by=created_by, connection=conn,
                )

            cur.execute("""INSERT INTO sana_fx_revaluation_run
                (id,ledger_id,fiscal_period_id,as_of_date,base_currency,rounding_mode,
                 journal_id,idempotency_key,created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(run_id),str(ledger_id),str(fiscal_period_id),as_of_date,base_currency,
                 rounding_mode,str(journal_id) if journal_id else None,idempotency_key,
                 str(created_by) if created_by else None))

            total_gain = total_loss = 0
            for obligation_id, party_id, direction, currency, rate_id, rate, calc in calculations:
                cur.execute("""INSERT INTO sana_fx_revaluation_item
                    (run_id,ledger_id,obligation_id,currency,rate_id,closing_rate,
                     outstanding_minor,carrying_base_minor,closing_base_minor,
                     unrealized_gain_minor,unrealized_loss_minor)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (str(run_id),str(ledger_id),str(obligation_id),currency,str(rate_id),
                     str(rate),calc.outstanding_minor,calc.carrying_base_minor,
                     calc.closing_base_minor,calc.unrealized_gain_minor,calc.unrealized_loss_minor))
                total_gain += calc.unrealized_gain_minor
                total_loss += calc.unrealized_loss_minor
            for advance_id, party_id, currency, rate_id, rate, calc in advance_calculations:
                cur.execute("""INSERT INTO sana_customer_advance_fx_revaluation_item
                    (run_id,ledger_id,advance_id,currency,rate_id,closing_rate,
                     outstanding_minor,carrying_base_minor,closing_base_minor,
                     unrealized_gain_minor,unrealized_loss_minor)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (str(run_id),str(ledger_id),str(advance_id),currency,str(rate_id),
                     str(rate),calc.outstanding_minor,calc.carrying_base_minor,
                     calc.closing_base_minor,calc.unrealized_gain_minor,calc.unrealized_loss_minor))
                total_gain += calc.unrealized_gain_minor
                total_loss += calc.unrealized_loss_minor

            if owns_connection:
                conn.commit()
            return FXRevaluationResult(run_id,journal_id,len(calculations)+len(advance_calculations),total_gain,total_loss)
        except Exception:
            if owns_connection:
                conn.rollback()
            raise
        finally:
            if owns_connection:
                conn.close()
