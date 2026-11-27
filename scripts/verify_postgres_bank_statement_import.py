"""PostgreSQL integration for durable, idempotent CSV/XLSX bank statement imports."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import uuid

from openpyxl import Workbook
from sqlalchemy import select
from sana_core.db import session_scope
from sana_core.models import BankStatement, BankStatementImport, BankStatementLine, LedgerAccount, Organization
from sana_core.bank_reconciliation import BankReconciliationError, import_bank_statement_file


def main():
    suffix = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        org = Organization(
            code=f"IMPORT-{suffix}", legal_name="SANA bank import test",
            display_name="SANA bank import test",
        )
        db.add(org)
        db.flush()
        account = LedgerAccount(
            organization_id=org.id, code=f"BANK-{suffix}",
            title="Import test bank", account_type="asset",
            currency="IRR", is_active=True,
        )
        db.add(account)
        db.flush()
        org_id, account_id = org.id, account.id

    csv_bytes = (
        "transaction_date,description,amount_minor,currency,bank_reference\n"
        "2026-11-27,Customer deposit,600,IRR,DEP-1\n"
        "2026-11-27,Customer deposit,400,IRR,DEP-2\n"
    ).encode("utf-8")
    mapping = {
        "transaction_date": "transaction_date",
        "description": "description",
        "amount_minor": "amount_minor",
        "currency": "currency",
        "bank_reference": "bank_reference",
    }
    imported = import_bank_statement_file(
        organization_id=org_id, ledger_account_id=account_id,
        statement_reference=f"CSV-{suffix}", statement_date=now,
        currency="IRR", opening_balance_minor=100,
        closing_balance_minor=1100, source_filename="bank.csv",
        raw_content=csv_bytes, column_map=mapping,
    )
    try:
        import_bank_statement_file(
            organization_id=org_id, ledger_account_id=account_id,
            statement_reference=f"CSV-DUP-{suffix}", statement_date=now,
            currency="IRR", opening_balance_minor=100,
            closing_balance_minor=1100, source_filename="duplicate.csv",
            raw_content=csv_bytes, column_map=mapping,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("An exact duplicate file was imported twice.")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Statement"
    sheet.append(["Date", "Narration", "Amount", "Currency"])
    sheet.append([now.replace(tzinfo=None), "Bank charge refund", 250, "IRR"])
    xlsx_buffer = BytesIO()
    workbook.save(xlsx_buffer)
    xlsx_bytes = xlsx_buffer.getvalue()
    xlsx_import = import_bank_statement_file(
        organization_id=org_id, ledger_account_id=account_id,
        statement_reference=f"XLSX-{suffix}", statement_date=now,
        currency="IRR", opening_balance_minor=0,
        closing_balance_minor=250, source_filename="bank.xlsx",
        raw_content=xlsx_bytes,
        column_map={
            "transaction_date": "Date", "description": "Narration",
            "amount_minor": "Amount", "currency": "Currency",
        },
        sheet_name="Statement",
    )

    # Persian bank exports may use Windows-1256 and localized column names.
    persian_csv = (
        "تاريخ,شرح,مبلغ,ارز\n"
        "2026-11-27,واريز مشتري,50,IRR\n"
    ).encode("cp1256")
    persian_import = import_bank_statement_file(
        organization_id=org_id, ledger_account_id=account_id,
        statement_reference=f"FA-{suffix}", statement_date=now,
        currency="IRR", opening_balance_minor=0,
        closing_balance_minor=50, source_filename="bank-fa.csv",
        raw_content=persian_csv,
        column_map={
            "transaction_date": "تاريخ", "description": "شرح",
            "amount_minor": "مبلغ", "currency": "ارز",
        },
    )

    # Date-only bank rows inherit the statement's local timezone (Iran UTC+03:30).
    iran_tz = timezone(timedelta(hours=3, minutes=30))
    iran_statement_date = datetime(2026, 11, 27, 0, 30, tzinfo=iran_tz)
    local_date_csv = (
        "date,description,amount_minor,currency\n"
        "2026-11-27,Local date deposit,10,IRR\n"
    ).encode("utf-8")
    local_date_import = import_bank_statement_file(
        organization_id=org_id, ledger_account_id=account_id,
        statement_reference=f"LOCAL-{suffix}", statement_date=iran_statement_date,
        currency="IRR", opening_balance_minor=0,
        closing_balance_minor=10, source_filename="bank-local.csv",
        raw_content=local_date_csv,
        column_map={
            "transaction_date": "date", "description": "description",
            "amount_minor": "amount_minor", "currency": "currency",
        },
    )

    try:
        import_bank_statement_file(
            organization_id=org_id, ledger_account_id=account_id,
            statement_reference=f"BAD-{suffix}", statement_date=now,
            currency="IRR", opening_balance_minor=0,
            closing_balance_minor=999, source_filename="bad.csv",
            raw_content=csv_bytes, column_map=mapping,
        )
    except BankReconciliationError:
        pass
    else:
        raise AssertionError("An import with an invalid closing balance was accepted.")

    with session_scope() as db:
        csv_record = db.get(BankStatementImport, imported["import_id"])
        xlsx_record = db.get(BankStatementImport, xlsx_import["import_id"])
        persian_record = db.get(BankStatementImport, persian_import["import_id"])
        persian_lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == persian_import["statement_id"]
        )))
        local_date_lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == local_date_import["statement_id"]
        )))
        csv_lines = list(db.scalars(select(BankStatementLine).where(
            BankStatementLine.statement_id == imported["statement_id"]
        )))
        statement_count = len(list(db.scalars(select(BankStatement.id).where(
            BankStatement.organization_id == org_id
        ))))
        if csv_record.raw_content != csv_bytes or csv_record.content_sha256 != imported["sha256"]:
            raise AssertionError("Original CSV bytes or hash were not preserved.")
        if xlsx_record.raw_content != xlsx_bytes or xlsx_record.file_format != "xlsx":
            raise AssertionError("Original XLSX bytes were not preserved.")
        if persian_record.raw_content != persian_csv or len(persian_lines) != 1 or persian_lines[0].description != "واريز مشتري":
            raise AssertionError("Persian Windows-1256 CSV was not decoded and imported correctly.")
        if len(local_date_lines) != 1 or local_date_lines[0].transaction_date.astimezone(iran_tz).date().isoformat() != "2026-11-27":
            raise AssertionError("Date-only bank rows did not inherit the statement's local timezone.")
        if len(csv_lines) != 2 or csv_record.row_count != 2:
            raise AssertionError("CSV rows were not imported exactly.")
        if statement_count != 4:
            raise AssertionError("Duplicate or invalid import created an extra statement.")
    print("PostgreSQL idempotent CSV/XLSX bank statement import: passed")


if __name__ == "__main__":
    main()
