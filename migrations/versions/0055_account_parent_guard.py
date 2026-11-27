"""Enforce organization-safe, type-safe and acyclic ledger account hierarchy."""
from alembic import op

revision = "0055_account_parent_guard"
down_revision = "0054_received_check_transfer"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1
            FROM ledger_accounts child
            JOIN ledger_accounts parent ON parent.id = child.parent_id
            WHERE child.organization_id <> parent.organization_id
               OR child.account_type <> parent.account_type
        ) THEN
            RAISE EXCEPTION 'Existing ledger account hierarchy crosses organization or account type';
        END IF;
    END;
    $$;
    """)

    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_ledger_account_parent()
    RETURNS trigger AS $$
    DECLARE
        parent_org_id varchar(36);
        parent_type varchar(24);
        has_cycle boolean;
    BEGIN
        IF TG_OP = 'UPDATE' THEN
            IF NEW.organization_id <> OLD.organization_id
               AND EXISTS (
                    SELECT 1 FROM ledger_accounts
                    WHERE parent_id = OLD.id
               ) THEN
                RAISE EXCEPTION 'Organization of a ledger account with child accounts cannot be changed'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.account_type <> OLD.account_type
               AND EXISTS (
                    SELECT 1 FROM ledger_accounts
                    WHERE parent_id = OLD.id
                      AND account_type <> NEW.account_type
               ) THEN
                RAISE EXCEPTION 'Account type cannot change while child accounts use the current type'
                    USING ERRCODE = '23514';
            END IF;
        END IF;

        IF NEW.parent_id IS NULL THEN
            RETURN NEW;
        END IF;

        IF NEW.parent_id = NEW.id THEN
            RAISE EXCEPTION 'A ledger account cannot be its own parent'
                USING ERRCODE = '23514';
        END IF;

        SELECT organization_id, account_type
          INTO parent_org_id, parent_type
          FROM ledger_accounts
         WHERE id = NEW.parent_id
         FOR KEY SHARE;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Ledger account parent does not exist'
                USING ERRCODE = '23503';
        END IF;

        IF parent_org_id <> NEW.organization_id THEN
            RAISE EXCEPTION 'Parent and child ledger accounts must belong to the same organization'
                USING ERRCODE = '23514';
        END IF;

        IF parent_type <> NEW.account_type THEN
            RAISE EXCEPTION 'Parent and child ledger accounts must have the same account type'
                USING ERRCODE = '23514';
        END IF;

        IF TG_OP = 'UPDATE' THEN
            WITH RECURSIVE ancestors(id, parent_id) AS (
                SELECT id, parent_id
                  FROM ledger_accounts
                 WHERE id = NEW.parent_id
                UNION
                SELECT parent.id, parent.parent_id
                  FROM ledger_accounts parent
                  JOIN ancestors a ON parent.id = a.parent_id
            )
            SELECT EXISTS(SELECT 1 FROM ancestors WHERE id = NEW.id)
              INTO has_cycle;

            IF has_cycle THEN
                RAISE EXCEPTION 'Ledger account hierarchy cannot contain a cycle'
                    USING ERRCODE = '23514';
            END IF;
        END IF;

        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)

    op.execute("""
    CREATE TRIGGER trg_ledger_account_parent_guard
    BEFORE INSERT OR UPDATE OF parent_id, organization_id, account_type
    ON ledger_accounts
    FOR EACH ROW
    EXECUTE FUNCTION sana_guard_ledger_account_parent();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_account_parent_guard ON ledger_accounts")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_ledger_account_parent()")
