"""Exercise the Python FX services against the PostgreSQL CI database."""
from __future__ import annotations
import os
import sys
from pathlib import Path
from datetime import date
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg

from sana_accounting.cash import CashTransaction, CashTransactionService
from sana_accounting.account_mappings import LedgerAccountMappingService
from sana_accounting.customer_advances import CustomerAdvanceReceipt, CustomerAdvanceService
from sana_accounting.fx_customer_advance_service import FXCustomerAdvanceService
from sana_accounting.fx_settlement_service import FXSettlementService
from sana_accounting.fx_revaluation_service import FXRevaluationService
from sana_accounting.fx_reversals import FXSettlementReversalService
from sana_accounting.fx_revaluation_reversals import FXRevaluationReversalService
from sana_accounting.fx_reconciliation import FXControlReconciliationService
from sana_accounting.period_close import FiscalPeriodCloseError, FiscalPeriodCloseService
from sana_accounting.period_close_approval import (
    FiscalPeriodCloseApprovalService, FiscalPeriodCloseApprovalError,
)
from sana_accounting.invoice_adapter import InvoiceObligationAdapter, InvoiceObligationSource
from sana_accounting.obligations import ObligationService
from sana_accounting.posting import JournalLine, JournalPostingService


def main() -> None:
    conn = psycopg.connect(
        host=os.getenv("PGHOST", "127.0.0.1"),
        port=int(os.getenv("PGPORT", "5432")),
        dbname=os.getenv("PGDATABASE", "sana_test"),
        user=os.getenv("PGUSER", "sana"),
        password=os.getenv("PGPASSWORD", "sana_test_password"),
    )
    try:
        business, ledger, period, party = uuid4(), uuid4(), uuid4(), uuid4()
        cash_gl, advance_cash_gl, clearing, ar, ap, advance_liability, gain, loss, unrealized_gain, unrealized_loss = [uuid4() for _ in range(10)]
        financial, advance_financial, invoice_id = uuid4(), uuid4(), uuid4()
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO sana_business_instance(id,code,display_name,base_currency)
                           VALUES (%s,%s,%s,'IRR')""",
                        (str(business), "FX-SVC-"+business.hex[:10], "FX service integration"))
            cur.execute("""INSERT INTO sana_business_currency
                           (business_instance_id,currency_code,is_enabled,is_base)
                           VALUES (%s,'IRR',true,true),(%s,'USD',true,false),(%s,'EUR',true,false)""",
                        (str(business),str(business),str(business)))
            cur.execute("""INSERT INTO sana_ledger(id,business_instance_id,code,name,base_currency,fiscal_year_label)
                           VALUES (%s,%s,'FX-SVC','FX service ledger','IRR','2026')""",
                        (str(ledger),str(business)))
            cur.execute("""INSERT INTO sana_fiscal_period(id,ledger_id,code,starts_on,ends_on)
                           VALUES (%s,%s,'FX-SVC-2026','2026-01-01','2026-12-31')""",
                        (str(period),str(ledger)))
            accounts = [
                (cash_gl,"1000","EUR Bank","asset","D",False),
                (advance_cash_gl,"1010","USD Advance Bank","asset","D",False),
                (clearing,"1190","FX Clearing","asset","D",False),
                (ar,"1200","Accounts Receivable","asset","D",True),
                (ap,"2100","Accounts Payable","liability","C",True),
                (advance_liability,"2200","Customer Advances","liability","C",True),
                (gain,"7100","Realized FX Gain","income","C",False),
                (loss,"8100","Realized FX Loss","expense","D",False),
                (unrealized_gain,"7200","Unrealized FX Gain","income","C",False),
                (unrealized_loss,"8200","Unrealized FX Loss","expense","D",False),
            ]
            for account_id, code, name, klass, normal, control in accounts:
                cur.execute("""INSERT INTO sana_account(id,ledger_id,code,name,account_class,normal_balance,is_control)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (str(account_id),str(ledger),code,name,klass,normal,control))
            mappings = [
                ("fx_settlement_clearing",clearing),("accounts_receivable",ar),
                ("accounts_payable",ap),("customer_advances",advance_liability),
                ("fx_realized_gain",gain),("fx_realized_loss",loss),
                ("fx_unrealized_gain",unrealized_gain),("fx_unrealized_loss",unrealized_loss),
            ]
            for code, account_id in mappings:
                cur.execute("""INSERT INTO sana_ledger_account_mapping(ledger_id,mapping_code,account_id)
                               VALUES (%s,%s,%s)""",(str(ledger),code,str(account_id)))
            cur.execute("""INSERT INTO sana_financial_account
                           (id,ledger_id,code,title,account_kind,gl_account_id,currency)
                           VALUES (%s,%s,'EUR-BANK','EUR Bank','bank',%s,'EUR'),
                                  (%s,%s,'USD-ADVANCE-BANK','USD Advance Bank','bank',%s,'USD')""",
                        (str(financial),str(ledger),str(cash_gl),
                         str(advance_financial),str(ledger),str(advance_cash_gl)))
            cur.execute("""INSERT INTO sana_party(id,business_instance_id,party_kind,display_name)
                           VALUES (%s,%s,'organization','FX service customer')""",
                        (str(party),str(business)))
            cur.execute("""INSERT INTO sana_exchange_rate
                           (business_instance_id,base_currency,quote_currency,rate,effective_at,
                            source_kind,status,approved_at)
                           VALUES (%s,'USD','IRR',42000,'2026-11-01T00:00:00Z','manual','approved',now())
                           RETURNING id""",(str(business),))
            usd_rate = cur.fetchone()[0]
            cur.execute("""INSERT INTO sana_exchange_rate
                           (business_instance_id,base_currency,quote_currency,rate,effective_at,
                            source_kind,status,approved_at)
                           VALUES (%s,'EUR','IRR',46000,'2026-11-01T00:00:00Z','manual','approved',now())
                           RETURNING id""",(str(business),))
            eur_rate = cur.fetchone()[0]
            cur.execute("""INSERT INTO sana_exchange_rate
                           (business_instance_id,base_currency,quote_currency,rate,effective_at,
                            source_kind,status,approved_at)
                           VALUES (%s,'USD','IRR',43000,'2026-11-28T00:00:00Z','manual','approved',now())
                           RETURNING id""",(str(business),))
            closing_rate = cur.fetchone()[0]
            cur.execute("""INSERT INTO sana_exchange_rate
                           (business_instance_id,base_currency,quote_currency,rate,effective_at,
                            source_kind,status,approved_at)
                           VALUES (%s,'USD','IRR',41000,'2026-11-28T00:00:00Z','manual','approved',now())
                           RETURNING id""",(str(business),))
            lower_advance_rate = cur.fetchone()[0]

        obligation_service = ObligationService(lambda: None)
        adapter = InvoiceObligationAdapter(obligation_service)
        obligation_id = adapter.create_from_invoice(InvoiceObligationSource(
            ledger_id=ledger, party_id=party, source_module="sales", source_id=invoice_id,
            invoice_number="FX-SVC-INV-1", status="posted", issue_date=date(2026,11,1),
            currency="USD", total_minor=10000, base_currency="IRR", base_total_minor=4200000,
            currency_minor_unit_digits=2, base_currency_minor_unit_digits=0,
            exchange_rate_id=usd_rate, exchange_rate="42000", fx_rounding_mode="ROUND_HALF_UP",
        ), connection=conn)

        cash_service = CashTransactionService(lambda: None)
        journal_service = JournalPostingService(lambda: None)
        journal_service.post(
            ledger_id=ledger, fiscal_period_id=period, journal_no=1,
            journal_date=date(2026,11,1), source_module="sales", source_type="invoice",
            source_id=invoice_id, description="Original USD invoice posting",
            lines=[
                JournalLine(account_id=ar, currency="USD", debit_minor=10000,
                            base_debit_minor=4200000, exchange_rate="42000"),
                JournalLine(account_id=gain, currency="USD", credit_minor=10000,
                            base_credit_minor=4200000, exchange_rate="42000"),
            ], idempotency_key="fx-svc-invoice-journal-1", connection=conn,
        )
        fx_service = FXSettlementService(lambda: None,cash_service,journal_service)
        payment = CashTransaction(
            ledger_id=ledger,financial_account_id=financial,counter_account_id=clearing,
            fiscal_period_id=period,direction="I",amount_minor=4500,base_amount_minor=2070000,
            currency="EUR",effective_date=date(2026,11,28),description="EUR receipt",
            idempotency_key="fx-svc-cash-1",counterparty_party_id=party,
        )
        posted = fx_service.settle(
            ledger_id=ledger,obligation_id=obligation_id,obligation_amount_minor=5000,
            cash_transaction=payment,settlement_exchange_rate_id=eur_rate,
            rounding_mode="ROUND_HALF_UP",idempotency_key="fx-svc-settle-1",connection=conn,
        )
        replay = fx_service.settle(
            ledger_id=ledger,obligation_id=obligation_id,obligation_amount_minor=5000,
            cash_transaction=payment,settlement_exchange_rate_id=eur_rate,
            rounding_mode="ROUND_HALF_UP",idempotency_key="fx-svc-settle-1",connection=conn,
        )
        assert replay.settlement_id == posted.settlement_id
        assert posted.calculation.realized_loss_minor == 30000

        revaluation_service = FXRevaluationService(lambda: None,journal_service)
        revaluation = revaluation_service.revalue(
            ledger_id=ledger,fiscal_period_id=period,as_of_date=date(2026,11,28),
            closing_rate_ids={"USD":closing_rate},rounding_mode="ROUND_HALF_UP",
            idempotency_key="fx-svc-revalue-1",connection=conn,
        )
        revaluation_replay = revaluation_service.revalue(
            ledger_id=ledger,fiscal_period_id=period,as_of_date=date(2026,11,28),
            closing_rate_ids={"USD":closing_rate},rounding_mode="ROUND_HALF_UP",
            idempotency_key="fx-svc-revalue-1",connection=conn,
        )
        assert revaluation_replay.run_id == revaluation.run_id
        assert revaluation.total_unrealized_gain_minor == 50000

        revaluation_reversal_service = FXRevaluationReversalService(lambda: None,journal_service)
        try:
            revaluation_reversal_service.reverse(
                ledger_id=ledger, original_run_id=revaluation.run_id,
                fiscal_period_id=period, reversal_date=date(2026,11,27),
                reason="Must not predate the original valuation",
                idempotency_key="fx-svc-revaluation-reversal-pre-date", connection=conn,
            )
        except ValueError as exc:
            assert "before its original valuation" in str(exc).lower()
        else:
            raise AssertionError("FX revaluation reversal must not predate its original run")
        revaluation_reversal = revaluation_reversal_service.reverse(
            ledger_id=ledger, original_run_id=revaluation.run_id,
            fiscal_period_id=period, reversal_date=date(2026,11,28),
            reason="Integration correction of period-end valuation",
            idempotency_key="fx-svc-revaluation-reversal-1", connection=conn,
        )
        assert not revaluation_reversal.already_reversed
        assert revaluation_reversal.reversal_journal_id is not None
        revaluation_reversal_replay = revaluation_reversal_service.reverse(
            ledger_id=ledger, original_run_id=revaluation.run_id,
            fiscal_period_id=period, reversal_date=date(2026,11,28),
            reason="Integration correction of period-end valuation",
            idempotency_key="fx-svc-revaluation-reversal-1", connection=conn,
        )
        assert revaluation_reversal_replay.already_reversed
        assert revaluation_reversal_replay.reversal_id == revaluation_reversal.reversal_id

        reversal_service = FXSettlementReversalService(lambda: None,cash_service,journal_service)
        refund = CashTransaction(
            ledger_id=ledger,financial_account_id=financial,counter_account_id=clearing,
            fiscal_period_id=period,direction="O",amount_minor=4500,base_amount_minor=2070000,
            currency="EUR",effective_date=date(2026,11,28),description="EUR refund",
            idempotency_key="fx-svc-refund-cash-1",counterparty_party_id=party,
        )
        reversal = reversal_service.reverse_and_refund(
            ledger_id=ledger,settlement_id=posted.settlement_id,obligation_amount_minor=5000,
            refund_transaction=refund,refund_exchange_rate_id=eur_rate,
            rounding_mode="ROUND_HALF_UP",reason="Integration refund",
            idempotency_key="fx-svc-reversal-1",connection=conn,
        )
        reversal_replay = reversal_service.reverse_and_refund(
            ledger_id=ledger,settlement_id=posted.settlement_id,obligation_amount_minor=5000,
            refund_transaction=refund,refund_exchange_rate_id=eur_rate,
            rounding_mode="ROUND_HALF_UP",reason="Integration refund",
            idempotency_key="fx-svc-reversal-1",connection=conn,
        )
        assert reversal_replay.reversal_id == reversal.reversal_id

        with conn.cursor() as cur:
            cur.execute("""SELECT settled_minor,open_base_carrying_minor FROM sana_obligation WHERE id=%s""",
                        (str(obligation_id),))
            settled, open_base = cur.fetchone()
            assert int(settled)==0 and int(open_base)==4200000, (settled,open_base)

        mapping_service = LedgerAccountMappingService(lambda: None)
        advance_service = CustomerAdvanceService(lambda: None,cash_service,mapping_service,journal_service)
        advance_id, advance_cash_id = advance_service.receive(CustomerAdvanceReceipt(
            ledger_id=ledger,party_id=party,financial_account_id=advance_financial,
            fiscal_period_id=period,amount_minor=10000,base_amount_minor=4300000,
            currency="USD",effective_date=date(2026,11,28),
            idempotency_key="fx-advance-receipt-1",description="USD customer advance",
            exchange_rate_id=closing_rate,rounding_mode="ROUND_HALF_UP",
        ),connection=conn)
        fx_advance_service = FXCustomerAdvanceService(lambda: None,mapping_service,journal_service)
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            advance_apply_no = int(cur.fetchone()[0])
        advance_application = fx_advance_service.apply_to_obligation(
            ledger_id=ledger,advance_id=advance_id,obligation_id=obligation_id,
            amount_minor=5000,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=advance_apply_no,idempotency_key="fx-advance-apply-1",connection=conn,
        )
        assert advance_application.advance_base_released_minor==2150000
        assert advance_application.receivable_base_settled_minor==2100000
        assert advance_application.realized_gain_minor==50000
        with conn.cursor() as cur:
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(advance_id),))
            assert int(cur.fetchone()[0])==2_150_000
        advance_application_replay = fx_advance_service.apply_to_obligation(
            ledger_id=ledger,advance_id=advance_id,obligation_id=obligation_id,
            amount_minor=5000,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=advance_apply_no,idempotency_key="fx-advance-apply-1",connection=conn,
        )
        assert advance_application_replay.application_id==advance_application.application_id

        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            advance_reverse_no = int(cur.fetchone()[0])
        advance_reversal = fx_advance_service.reverse_application(
            ledger_id=ledger,application_id=advance_application.application_id,
            amount_minor=2000,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=advance_reverse_no,reason="Partial correction of advance allocation",
            idempotency_key="fx-advance-reverse-1",connection=conn,
        )
        assert advance_reversal.advance_base_released_minor==860000
        assert advance_reversal.receivable_base_settled_minor==840000
        assert advance_reversal.realized_gain_minor==20000
        with conn.cursor() as cur:
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(advance_id),))
            assert int(cur.fetchone()[0])==3_010_000
        advance_reversal_replay = fx_advance_service.reverse_application(
            ledger_id=ledger,application_id=advance_application.application_id,
            amount_minor=2000,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=advance_reverse_no,reason="Partial correction of advance allocation",
            idempotency_key="fx-advance-reverse-1",connection=conn,
        )
        assert advance_reversal_replay.reversal_id==advance_reversal.reversal_id

        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            advance_reapply_no = int(cur.fetchone()[0])
        advance_reapplication = fx_advance_service.apply_to_obligation(
            ledger_id=ledger,advance_id=advance_id,obligation_id=obligation_id,
            amount_minor=1000,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=advance_reapply_no,idempotency_key="fx-advance-reapply-1",connection=conn,
        )
        assert advance_reapplication.advance_base_released_minor==430000
        assert advance_reapplication.receivable_base_settled_minor==420000
        assert advance_reapplication.realized_gain_minor==10000
        with conn.cursor() as cur:
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(advance_id),))
            assert int(cur.fetchone()[0])==2_580_000

        # A second receipt at a lower carrying rate realizes an FX loss on application.
        second_advance_id, _ = advance_service.receive(CustomerAdvanceReceipt(
            ledger_id=ledger,party_id=party,financial_account_id=advance_financial,
            fiscal_period_id=period,amount_minor=2000,base_amount_minor=820000,
            currency="USD",effective_date=date(2026,11,28),
            idempotency_key="fx-advance-receipt-2",description="Second USD customer advance",
            exchange_rate_id=lower_advance_rate,rounding_mode="ROUND_HALF_UP",
        ),connection=conn)
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM sana_cash_transaction WHERE ledger_id=%s",(str(ledger),))
            cash_count_after_advance_receipts = int(cur.fetchone()[0])
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            loss_apply_no = int(cur.fetchone()[0])
        loss_application = fx_advance_service.apply_to_obligation(
            ledger_id=ledger,advance_id=second_advance_id,obligation_id=obligation_id,
            amount_minor=1000,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=loss_apply_no,idempotency_key="fx-advance-loss-apply-1",connection=conn,
        )
        assert loss_application.advance_base_released_minor==410000
        assert loss_application.receivable_base_settled_minor==420000
        assert loss_application.realized_loss_minor==10000
        with conn.cursor() as cur:
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(second_advance_id),))
            assert int(cur.fetchone()[0])==410_000
        try:
            fx_advance_service.reverse_application(
                ledger_id=ledger,application_id=loss_application.application_id,
                amount_minor=100,fiscal_period_id=period,effective_date=date(2026,11,27),
                journal_no=999999,reason="Must not predate application",
                idempotency_key="fx-advance-loss-pre-date",connection=conn,
            )
        except ValueError:
            pass
        else:
            raise AssertionError("FX advance reversal predating its application must be rejected")
        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            loss_reverse_no = int(cur.fetchone()[0])
        loss_reversal = fx_advance_service.reverse_application(
            ledger_id=ledger,application_id=loss_application.application_id,
            amount_minor=500,fiscal_period_id=period,effective_date=date(2026,11,28),
            journal_no=loss_reverse_no,reason="Partial reversal of loss-bearing allocation",
            idempotency_key="fx-advance-loss-reverse-1",connection=conn,
        )
        assert loss_reversal.advance_base_released_minor==205000
        assert loss_reversal.receivable_base_settled_minor==210000
        assert loss_reversal.realized_loss_minor==5000
        with conn.cursor() as cur:
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(second_advance_id),))
            assert int(cur.fetchone()[0])==615_000
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                            (str(ledger),))
                over_reverse_no = int(cur.fetchone()[0])
            fx_advance_service.reverse_application(
                ledger_id=ledger,application_id=loss_application.application_id,
                amount_minor=501,fiscal_period_id=period,effective_date=date(2026,11,28),
                journal_no=over_reverse_no,reason="Must exceed remaining reversal capacity",
                idempotency_key="fx-advance-loss-over-reverse",connection=conn,
            )
        except ValueError:
            pass
        else:
            raise AssertionError("FX advance reversal exceeded the original unreversed native amount")

        with conn.cursor() as cur:
            cur.execute("SAVEPOINT fx_advance_reversal_immutable")
            try:
                cur.execute("""UPDATE sana_customer_advance_fx_application_reversal
                               SET reason='tampered' WHERE id=%s""",(str(loss_reversal.reversal_id),))
            except psycopg.Error:
                cur.execute("ROLLBACK TO SAVEPOINT fx_advance_reversal_immutable")
            else:
                raise AssertionError("FX advance reversal rows must be immutable")

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM sana_cash_transaction WHERE ledger_id=%s",(str(ledger),))
            assert int(cur.fetchone()[0])==cash_count_after_advance_receipts, "FX advance applications and reversals must not create cash movements"

        # Revalue all open items, including both customer advances, in one run.
        # At 42,000 IRR/USD, the first advance produces a liability FX gain and
        # the second produces a liability FX loss.
        advance_revaluation = revaluation_service.revalue(
            ledger_id=ledger,fiscal_period_id=period,as_of_date=date(2026,11,28),
            closing_rate_ids={"USD":usd_rate},rounding_mode="ROUND_HALF_UP",
            idempotency_key="fx-svc-revalue-with-advances",connection=conn,
        )
        assert advance_revaluation.item_count==3, advance_revaluation
        assert advance_revaluation.total_unrealized_gain_minor==60000, advance_revaluation
        assert advance_revaluation.total_unrealized_loss_minor==15000, advance_revaluation
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM sana_customer_advance_fx_revaluation_item WHERE run_id=%s",
                        (str(advance_revaluation.run_id),))
            assert int(cur.fetchone()[0])==2
            cur.execute("SAVEPOINT fx_advance_revaluation_immutable")
            try:
                cur.execute("""UPDATE sana_customer_advance_fx_revaluation_item
                               SET closing_base_minor=closing_base_minor+1
                               WHERE run_id=%s AND advance_id=%s""",
                            (str(advance_revaluation.run_id),str(advance_id)))
            except psycopg.Error:
                cur.execute("ROLLBACK TO SAVEPOINT fx_advance_revaluation_immutable")
            else:
                raise AssertionError("Customer advance FX revaluation snapshots must be immutable")
        advance_revaluation_replay = revaluation_service.revalue(
            ledger_id=ledger,fiscal_period_id=period,as_of_date=date(2026,11,28),
            closing_rate_ids={"USD":usd_rate},rounding_mode="ROUND_HALF_UP",
            idempotency_key="fx-svc-revalue-with-advances",connection=conn,
        )
        assert advance_revaluation_replay.run_id==advance_revaluation.run_id
        with conn.cursor() as cur:
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(advance_id),))
            assert int(cur.fetchone()[0])==2_520_000
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(second_advance_id),))
            assert int(cur.fetchone()[0])==630_000

        advance_revaluation_reversal = revaluation_reversal_service.reverse(
            ledger_id=ledger,original_run_id=advance_revaluation.run_id,
            fiscal_period_id=period,reversal_date=date(2026,11,28),
            reason="Reverse combined open-item and customer advance valuation",
            idempotency_key="fx-svc-revalue-with-advances-reversal",connection=conn,
        )
        assert not advance_revaluation_reversal.already_reversed
        assert advance_revaluation_reversal.item_count==3
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM sana_cash_transaction WHERE ledger_id=%s",(str(ledger),))
            assert int(cur.fetchone()[0])==cash_count_after_advance_receipts, "FX revaluation and reversal must not create cash movements"
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(advance_id),))
            assert int(cur.fetchone()[0])==2_580_000
            cur.execute("SELECT open_base_carrying_minor FROM sana_customer_advance WHERE id=%s",
                        (str(second_advance_id),))
            assert int(cur.fetchone()[0])==615_000

        # A later allocation must make reversal of the older revaluation unsafe.
        active_advance_revaluation = revaluation_service.revalue(
            ledger_id=ledger,fiscal_period_id=period,as_of_date=date(2026,11,28),
            closing_rate_ids={"USD":usd_rate},rounding_mode="ROUND_HALF_UP",
            idempotency_key="fx-svc-revalue-before-next-allocation",connection=conn,
        )
        # Backdated settlement/application activity must not invalidate an active valuation snapshot.
        chronology_guard_cases = [
            ("sana_fx_settlement", "id,ledger_id,obligation_id,effective_date",
             (str(uuid4()),str(ledger),str(obligation_id),date(2026,11,28))),
            ("sana_fx_settlement_reversal", "id,ledger_id,obligation_id,effective_date",
             (str(uuid4()),str(ledger),str(obligation_id),date(2026,11,28))),
            ("sana_customer_advance_fx_application", "id,ledger_id,advance_id,obligation_id,effective_date",
             (str(uuid4()),str(ledger),str(advance_id),str(obligation_id),date(2026,11,28))),
            ("sana_customer_advance_fx_application_reversal", "id,ledger_id,advance_id,obligation_id,effective_date",
             (str(uuid4()),str(ledger),str(advance_id),str(obligation_id),date(2026,11,28))),
        ]
        with conn.cursor() as cur:
            for index,(table,columns,values) in enumerate(chronology_guard_cases):
                savepoint=f"fx_chronology_guard_{index}"
                cur.execute(f"SAVEPOINT {savepoint}")
                placeholders=",".join(["%s"]*len(values))
                try:
                    cur.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",values)
                except psycopg.Error as exc:
                    assert "FX activity date must be later" in str(exc)
                    cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                else:
                    cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    raise AssertionError(f"Backdated activity was not blocked for {table}")
                cur.execute(f"RELEASE SAVEPOINT {savepoint}")

        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            post_revalue_apply_no=int(cur.fetchone()[0])
        post_revalue_application=fx_advance_service.apply_to_obligation(
            ledger_id=ledger,advance_id=advance_id,obligation_id=obligation_id,
            amount_minor=1000,fiscal_period_id=period,effective_date=date(2026,11,29),
            journal_no=post_revalue_apply_no,idempotency_key="fx-advance-apply-after-revaluation",
            connection=conn,
        )
        assert post_revalue_application.advance_base_released_minor==420000
        try:
            revaluation_reversal_service.reverse(
                ledger_id=ledger,original_run_id=active_advance_revaluation.run_id,
                fiscal_period_id=period,reversal_date=date(2026,11,28),
                reason="Must be blocked after subsequent advance allocation",
                idempotency_key="fx-svc-revalue-reversal-after-allocation",connection=conn,
            )
        except ValueError as exc:
            assert "later allocation" in str(exc).lower()
        else:
            raise AssertionError("Revaluation reversal must be blocked after subsequent advance allocation")

        reconciliation = FXControlReconciliationService(lambda: None).reconcile(
            ledger_id=ledger, fiscal_period_id=period, as_of_date=date(2026,11,29),
            connection=conn,
        )
        assert reconciliation.passed, reconciliation
        assert reconciliation.missing_base_snapshots == 0
        assert all(row.difference_minor == 0 for row in reconciliation.currency_checks)
        assert all(row.difference_minor == 0 for row in reconciliation.base_checks)

        close_service = FiscalPeriodCloseService(lambda: None)
        # A subledger item without its GL control posting must block close.
        unmatched_invoice_id = uuid4()
        adapter.create_from_invoice(InvoiceObligationSource(
            ledger_id=ledger, party_id=party, source_module="sales", source_id=unmatched_invoice_id,
            invoice_number="FX-SVC-INV-2", status="posted", issue_date=date(2026,11,2),
            currency="USD", total_minor=1000, base_currency="IRR", base_total_minor=420000,
            currency_minor_unit_digits=2, base_currency_minor_unit_digits=0,
            exchange_rate_id=usd_rate, exchange_rate="42000", fx_rounding_mode="ROUND_HALF_UP",
        ), connection=conn)
        try:
            close_service.close(ledger_id=ledger, fiscal_period_id=period, connection=conn)
            raise AssertionError("Close must be blocked while an open item is missing its GL posting.")
        except FiscalPeriodCloseError as exc:
            assert "reconciliation" in str(exc).lower()
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM sana_fiscal_period WHERE id=%s", (str(period),))
            assert cur.fetchone()[0] == "open"
            cur.execute("SELECT COUNT(*) FROM sana_fiscal_period_close_snapshot WHERE fiscal_period_id=%s",
                        (str(period),))
            assert int(cur.fetchone()[0]) == 0

        with conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(journal_no),0)+1 FROM sana_journal WHERE ledger_id=%s",
                        (str(ledger),))
            unmatched_journal_no = int(cur.fetchone()[0])
        journal_service.post(
            ledger_id=ledger, fiscal_period_id=period, journal_no=unmatched_journal_no,
            journal_date=date(2026,11,2), source_module="sales", source_type="invoice",
            source_id=unmatched_invoice_id, description="Matching USD invoice control posting",
            lines=[
                JournalLine(account_id=ar, currency="USD", debit_minor=1000,
                            base_debit_minor=420000, exchange_rate="42000"),
                JournalLine(account_id=gain, currency="USD", credit_minor=1000,
                            base_credit_minor=420000, exchange_rate="42000"),
            ], idempotency_key="fx-svc-invoice-journal-2", connection=conn,
        )
        approval_service = FiscalPeriodCloseApprovalService(lambda: None)
        requester_id, approver_id = uuid4(), uuid4()
        close_request = approval_service.request(
            ledger_id=ledger, fiscal_period_id=period,
            request_reason="All November control accounts reconciled",
            idempotency_key="period-close-request-2026-11",
            requested_by=requester_id, connection=conn,
        )
        assert close_request.status == "pending" and not close_request.already_requested
        request_replay = approval_service.request(
            ledger_id=ledger, fiscal_period_id=period,
            request_reason="All November control accounts reconciled",
            idempotency_key="period-close-request-2026-11",
            requested_by=requester_id, connection=conn,
        )
        assert request_replay.request_id == close_request.request_id
        assert request_replay.already_requested
        try:
            approval_service.approve(
                request_id=close_request.request_id, approver_id=requester_id,
                connection=conn,
            )
            raise AssertionError("Requester must not approve their own close request.")
        except FiscalPeriodCloseApprovalError as exc:
            assert "different users" in str(exc).lower()
        closed = approval_service.approve(
            request_id=close_request.request_id, approver_id=approver_id,
            decision_reason="Reviewed reconciliation evidence and approved",
            connection=conn,
        )
        assert closed.status == "approved" and closed.decided_by == approver_id
        assert len(closed.close_snapshot_sha256) == 64
        replay_close = approval_service.approve(
            request_id=close_request.request_id, approver_id=uuid4(), connection=conn,
        )
        assert replay_close.status == "approved"
        assert replay_close.decided_by == approver_id
        assert replay_close.close_snapshot_sha256 == closed.close_snapshot_sha256
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM sana_fiscal_period WHERE id=%s", (str(period),))
            assert cur.fetchone()[0] == "closed"
            cur.execute("SELECT status,decided_by FROM sana_fiscal_period_close_request WHERE id=%s",
                        (str(close_request.request_id),))
            request_status, decided_by = cur.fetchone()
            assert request_status == "approved" and str(decided_by) == str(approver_id)
            cur.execute("SELECT event_type FROM sana_fiscal_period_close_event WHERE request_id=%s ORDER BY event_at",
                        (str(close_request.request_id),))
            assert [row[0] for row in cur.fetchall()] == ["requested","approved"]
            cur.execute("""SELECT reconciliation_passed,report_sha256
                           FROM sana_fiscal_period_close_snapshot WHERE fiscal_period_id=%s""",
                        (str(period),))
            snapshot = cur.fetchone()
            assert snapshot[0] is True and snapshot[1].strip() == closed.close_snapshot_sha256
        conn.commit()
        print("SANA Python FX settlement, revaluation, reversal, reconciliation, fiscal close and idempotency services passed")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
