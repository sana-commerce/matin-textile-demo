"""Integration check for PostgreSQL journal-line tenant isolation triggers."""
import os
import uuid

from sqlalchemy import create_engine, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sana_core.models import JournalEntry, JournalLine, LedgerAccount, Organization


def main():
    url = os.environ.get("SANA_DATABASE_URL")
    if not url:
        raise SystemExit("SANA_DATABASE_URL is required")
    engine = create_engine(url, pool_pre_ping=True)
    suffix = uuid.uuid4().hex[:10]

    with Session(engine) as db:
        org_a = Organization(
            code=f"ORG-A-{suffix}",
            legal_name="Tenant Guard A",
            display_name="Tenant Guard A",
        )
        org_b = Organization(
            code=f"ORG-B-{suffix}",
            legal_name="Tenant Guard B",
            display_name="Tenant Guard B",
        )
        db.add_all([org_a, org_b])
        db.flush()

        account_a = LedgerAccount(
            organization_id=org_a.id,
            code=f"1000-{suffix}",
            title="Cash A",
            account_type="asset",
            currency="IRR",
            is_active=True,
        )
        account_b = LedgerAccount(
            organization_id=org_b.id,
            code=f"1000-{suffix}",
            title="Cash B",
            account_type="asset",
            currency="IRR",
            is_active=True,
        )
        entry = JournalEntry(
            organization_id=org_a.id,
            entry_no=f"JG-{suffix}",
            entry_date=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
            description="PostgreSQL tenant guard integration test",
            status="draft",
        )
        db.add_all([account_a, account_b, entry])
        db.commit()
        org_a_id, org_b_id = org_a.id, org_b.id
        account_a_id, account_b_id, entry_id = account_a.id, account_b.id, entry.id

    with Session(engine) as db:
        db.add(JournalLine(
            journal_entry_id=entry_id,
            account_id=account_b_id,
            debit_minor=100,
            credit_minor=0,
            currency="IRR",
        ))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("Cross-organization journal line was unexpectedly accepted")

    with Session(engine) as db:
        db.add(JournalLine(
            journal_entry_id=entry_id,
            account_id=account_a_id,
            debit_minor=100,
            credit_minor=0,
            currency="IRR",
        ))
        db.commit()

    with Session(engine) as db:
        try:
            db.execute(
                update(LedgerAccount)
                .where(LedgerAccount.id == account_a_id)
                .values(organization_id=org_b_id)
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("Re-parenting a ledger account used by journal lines was unexpectedly accepted")

    engine.dispose()
    print("PostgreSQL journal-line organization guard: passed")


if __name__ == "__main__":
    main()
