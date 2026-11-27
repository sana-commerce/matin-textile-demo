"""Require journal line currency to match its ledger account currency."""
from alembic import op

revision = "0051_journal_line_currency_guard"
down_revision = "0050_journal_branch_org_guard"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_check_journal_line_org_match()
    RETURNS trigger AS $$
    DECLARE
        entry_org_id varchar(36);
        account_org_id varchar(36);
        account_currency varchar(12);
    BEGIN
        SELECT organization_id INTO entry_org_id
          FROM journal_entries WHERE id = NEW.journal_entry_id;
        SELECT organization_id, currency
          INTO account_org_id, account_currency
          FROM ledger_accounts WHERE id = NEW.account_id;

        IF entry_org_id IS NULL OR account_org_id IS NULL
           OR entry_org_id <> account_org_id THEN
            RAISE EXCEPTION
              'Journal entry and ledger account must belong to the same organization'
              USING ERRCODE = '23514';
        END IF;

        IF upper(trim(account_currency)) <> upper(trim(NEW.currency)) THEN
            RAISE EXCEPTION
              'Journal line currency must match its ledger account currency'
              USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)


def downgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_check_journal_line_org_match()
    RETURNS trigger AS $$
    DECLARE
        entry_org_id varchar(36);
        account_org_id varchar(36);
    BEGIN
        SELECT organization_id INTO entry_org_id
          FROM journal_entries WHERE id = NEW.journal_entry_id;
        SELECT organization_id INTO account_org_id
          FROM ledger_accounts WHERE id = NEW.account_id;

        IF entry_org_id IS NULL OR account_org_id IS NULL
           OR entry_org_id <> account_org_id THEN
            RAISE EXCEPTION
              'Journal entry and ledger account must belong to the same organization'
              USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
