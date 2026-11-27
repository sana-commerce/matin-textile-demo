"""Enforce organization ownership for journal entry branches."""
from alembic import op

revision = "0050_journal_branch_org_guard"
down_revision = "0049_journal_line_org_guard"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_check_journal_entry_branch_org_match()
    RETURNS trigger AS $$
    DECLARE branch_org_id varchar(36);
    BEGIN
        IF NEW.branch_id IS NULL THEN
            RETURN NEW;
        END IF;
        SELECT organization_id INTO branch_org_id
          FROM branches WHERE id = NEW.branch_id;
        IF branch_org_id IS NULL OR branch_org_id <> NEW.organization_id THEN
            RAISE EXCEPTION
              'Journal entry branch must belong to the same organization'
              USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_journal_entry_branch_org_match
    BEFORE INSERT OR UPDATE OF branch_id, organization_id
    ON journal_entries
    FOR EACH ROW
    EXECUTE FUNCTION sana_check_journal_entry_branch_org_match();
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
            ELSIF TG_TABLE_NAME = 'branches' AND EXISTS (
                SELECT 1 FROM journal_entries
                 WHERE branch_id = OLD.id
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
    op.execute("""
    CREATE TRIGGER trg_journal_branch_org_immutable
    BEFORE UPDATE OF organization_id ON branches
    FOR EACH ROW
    EXECUTE FUNCTION sana_prevent_financial_parent_org_change();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_journal_branch_org_immutable ON branches")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_entry_branch_org_match ON journal_entries")
    op.execute("DROP FUNCTION IF EXISTS sana_check_journal_entry_branch_org_match()")
