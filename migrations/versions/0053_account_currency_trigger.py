"""Attach the historical ledger-account currency guard to currency updates."""
from alembic import op

revision = "0053_account_currency_trigger"
down_revision = "0052_account_currency_lock"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TRIGGER trg_ledger_account_currency_immutable
    BEFORE UPDATE OF currency ON ledger_accounts
    FOR EACH ROW
    EXECUTE FUNCTION sana_prevent_financial_parent_org_change();
    """)


def downgrade():
    op.execute("""
    DROP TRIGGER IF EXISTS trg_ledger_account_currency_immutable
    ON ledger_accounts;
    """)
