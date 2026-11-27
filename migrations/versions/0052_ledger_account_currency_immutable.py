"""Prevent changing ledger account currency after journal usage."""
from alembic import op

revision = "0052_ledger_account_currency_immutable"
down_revision = "0051_journal_line_currency_guard"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_prevent_financial_parent_org_change()
    RETURNS trigger AS $$
    BEGIN
        IF TG_TABLE_NAME = 'ledger_accounts' THEN
            IF NEW.currency <> OLD.currency AND EXISTS (
                SELECT 1 FROM journal_lines WHERE account_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Currency of a ledger account used by journal lines cannot be changed'
                  USING ERRCODE = '23514';
            END IF;
        END IF;

        IF NEW.organization_id <> OLD.organization_id THEN
            IF TG_TABLE_NAME = 'journal_entries' AND EXISTS (
                SELECT 1 FROM journal_lines WHERE journal_entry_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a journal entry with lines cannot be changed'
                  USING ERRCODE = '23514';
            ELSIF TG_TABLE_NAME = 'ledger_accounts' AND EXISTS (
                SELECT 1 FROM journal_lines WHERE account_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a ledger account used by journal lines cannot be changed'
                  USING ERRCODE = '23514';
            ELSIF TG_TABLE_NAME = 'branches' AND EXISTS (
                SELECT 1 FROM journal_entries WHERE branch_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a branch used by journal entries cannot be changed'
                  USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)


def downgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_prevent_financial_parent_org_change()
    RETURNS trigger AS $$
    BEGIN
        IF NEW.organization_id <> OLD.organization_id THEN
            IF TG_TABLE_NAME = 'journal_entries' AND EXISTS (
                SELECT 1 FROM journal_lines WHERE journal_entry_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a journal entry with lines cannot be changed'
                  USING ERRCODE = '23514';
            ELSIF TG_TABLE_NAME = 'ledger_accounts' AND EXISTS (
                SELECT 1 FROM journal_lines WHERE account_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a ledger account used by journal lines cannot be changed'
                  USING ERRCODE = '23514';
            ELSIF TG_TABLE_NAME = 'branches' AND EXISTS (
                SELECT 1 FROM journal_entries WHERE branch_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a branch used by journal entries cannot be changed'
                  USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
