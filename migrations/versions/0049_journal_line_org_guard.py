"""Prevent cross-organization ledger accounts from entering journal entries."""
from alembic import op

revision = "0049_journal_line_org_guard"
down_revision = "0048_journal_line_integrity"
branch_labels = None
depends_on = None


def upgrade():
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
    op.execute("""
    CREATE TRIGGER trg_journal_line_org_match
    BEFORE INSERT OR UPDATE OF journal_entry_id, account_id
    ON journal_lines
    FOR EACH ROW
    EXECUTE FUNCTION sana_check_journal_line_org_match();
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_prevent_financial_parent_org_change()
    RETURNS trigger AS $$
    BEGIN
        IF NEW.organization_id <> OLD.organization_id THEN
            IF TG_TABLE_NAME = 'journal_entries' AND EXISTS (
                SELECT 1 FROM journal_lines
                 WHERE journal_entry_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a journal entry with lines cannot be changed'
                  USING ERRCODE = '23514';
            ELSIF TG_TABLE_NAME = 'ledger_accounts' AND EXISTS (
                SELECT 1 FROM journal_lines
                 WHERE account_id = OLD.id
            ) THEN
                RAISE EXCEPTION
                  'Organization of a ledger account used by journal lines cannot be changed'
                  USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_journal_entry_org_immutable
    BEFORE UPDATE OF organization_id ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION sana_prevent_financial_parent_org_change();
    """)
    op.execute("""
    CREATE TRIGGER trg_ledger_account_org_immutable
    BEFORE UPDATE OF organization_id ON ledger_accounts
    FOR EACH ROW EXECUTE FUNCTION sana_prevent_financial_parent_org_change();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_account_org_immutable ON ledger_accounts")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_entry_org_immutable ON journal_entries")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_line_org_match ON journal_lines")
    op.execute("DROP FUNCTION IF EXISTS sana_prevent_financial_parent_org_change()")
    op.execute("DROP FUNCTION IF EXISTS sana_check_journal_line_org_match()")
