"""Integration check for PostgreSQL journal-line tenant isolation triggers."""
import os
import uuid

# Register the shared journal fiscal-period assignment guard.
import sana_core.db  # noqa: F401
from datetime import datetime, timezone

from sqlalchemy import create_engine, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sana_core.models import Branch, JournalEntry, JournalLine, LedgerAccount, Organization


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
        branch_a = Branch(
            organization_id=org_a.id,
            code=f"BR-A-{suffix}",
            name="Branch A",
        )
        branch_b = Branch(
            organization_id=org_b.id,
            code=f"BR-B-{suffix}",
            name="Branch B",
        )
        entry = JournalEntry(
            organization_id=org_a.id,
            entry_no=f"JG-{suffix}",
            entry_date=datetime.now(timezone.utc),
            description="PostgreSQL tenant guard integration test",
            status="draft",
        )
        db.add_all([account_a, account_b, branch_a, branch_b, entry])
        db.commit()
        org_a_id, org_b_id = org_a.id, org_b.id
        account_a_id, account_b_id, entry_id = account_a.id, account_b.id, entry.id
        branch_a_id, branch_b_id = branch_a.id, branch_b.id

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
            currency="USD",
        ))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("A journal line with a currency different from its account was unexpectedly accepted")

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
                .values(currency="USD")
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("Changing the currency of a ledger account with journal history was unexpectedly accepted")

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

 
    with Session(engine) as db:
        try:
            db.execute(
                update(JournalEntry)
                .where(JournalEntry.id == entry_id)
                .values(branch_id=branch_b_id)
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("A journal entry accepted a branch from another organization")

    with Session(engine) as db:
        db.execute(
            update(JournalEntry)
            .where(JournalEntry.id == entry_id)
            .values(branch_id=branch_a_id)
        )
        db.commit()

    with Session(engine) as db:
        try:
            db.execute(
                update(Branch)
                .where(Branch.id == branch_a_id)
                .values(organization_id=org_b_id)
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("Re-parenting a branch used by a journal entry was unexpectedly accepted")

    # Ledger account parent hierarchy must remain same-org, same-type and acyclic.
    with Session(engine) as db:
        parent_a = LedgerAccount(
            organization_id=org_b_id, code=f"PARENT-{suffix}",
            title="Parent A", account_type="asset", currency="IRR",
        )
        child_a = LedgerAccount(
            organization_id=org_b_id, code=f"CHILD-{suffix}",
            title="Child A", account_type="asset", currency="IRR",
        )
        parent_b = LedgerAccount(
            organization_id=org_b_id, code=f"PARENT-B-{suffix}",
            title="Parent B", account_type="asset", currency="IRR",
        )
        wrong_type = LedgerAccount(
            organization_id=org_b_id, code=f"EXP-{suffix}",
            title="Expense parent", account_type="expense", currency="IRR",
        )
        db.add_all([parent_a, child_a, parent_b, wrong_type])
        db.flush()
        child_a.parent_id = parent_a.id
        db.commit()
        parent_a_id, child_a_id, parent_b_id, wrong_type_id = (
            parent_a.id, child_a.id, parent_b.id, wrong_type.id
        )

    with Session(engine) as db:
        invalid_child = LedgerAccount(
            organization_id=org_b_id, code=f"FOREIGN-PARENT-{suffix}",
            title="Invalid foreign parent", account_type="asset",
            currency="IRR", parent_id=account_a_id,
        )
        db.add(invalid_child)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("A child account accepted a parent from another organization")

    with Session(engine) as db:
        invalid_child = LedgerAccount(
            organization_id=org_b_id, code=f"TYPE-PARENT-{suffix}",
            title="Invalid parent type", account_type="asset",
            currency="IRR", parent_id=wrong_type_id,
        )
        db.add(invalid_child)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("A child account accepted a parent with a different account type")

    with Session(engine) as db:
        try:
            db.execute(
                update(LedgerAccount)
                .where(LedgerAccount.id == parent_a_id)
                .values(parent_id=child_a_id)
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("A ledger account hierarchy cycle was unexpectedly accepted")

    with Session(engine) as db:
        self_parent = LedgerAccount(
            organization_id=org_b_id, code=f"SELF-{suffix}",
            title="Self parent", account_type="asset", currency="IRR",
        )
        db.add(self_parent)
        db.flush()
        self_parent_id = self_parent.id
        try:
            db.execute(
                update(LedgerAccount)
                .where(LedgerAccount.id == self_parent_id)
                .values(parent_id=self_parent_id)
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("A ledger account was unexpectedly allowed to parent itself")

    with Session(engine) as db:
        try:
            db.execute(
                update(LedgerAccount)
                .where(LedgerAccount.id == parent_a_id)
                .values(organization_id=org_a_id)
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("Re-parenting a ledger parent with child accounts was unexpectedly accepted")

    with Session(engine) as db:
        try:
            db.execute(
                update(LedgerAccount)
                .where(LedgerAccount.id == parent_a_id)
                .values(account_type="expense")
            )
            db.commit()
        except IntegrityError:
            db.rollback()
        else:
            db.rollback()
            raise AssertionError("Changing a parent account type against its children was unexpectedly accepted")

    engine.dispose()
    print("PostgreSQL journal, branch and immutable-account guards: passed")


if __name__ == "__main__":
    main()
