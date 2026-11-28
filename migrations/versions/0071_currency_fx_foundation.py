"""Introduce currency registry, organization currency settings and approved FX rates."""
from alembic import op
import sqlalchemy as sa

revision = "0071_currency_fx_foundation"
down_revision = "0070_sana_instance_registry"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "currencies",
        sa.Column("code", sa.String(length=12), primary_key=True),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("currency_kind", sa.String(length=16), nullable=False, server_default="iso4217"),
        sa.Column("minor_unit_digits", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("currency_kind IN ('iso4217', 'custom')", name="ck_currency_kind"),
        sa.CheckConstraint("minor_unit_digits BETWEEN 0 AND 4", name="ck_currency_minor_digits"),
    )

    currencies = sa.table(
        "currencies",
        sa.column("code", sa.String(12)),
        sa.column("display_name", sa.String(100)),
        sa.column("currency_kind", sa.String(16)),
        sa.column("minor_unit_digits", sa.Integer()),
        sa.column("is_active", sa.Boolean()),
    )
    op.bulk_insert(currencies, [
        {"code": "IRR", "display_name": "Iranian rial", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "IRT", "display_name": "Iranian toman (business-defined)", "currency_kind": "custom",
         "minor_unit_digits": 0, "is_active": True},
        {"code": "USD", "display_name": "US dollar", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "EUR", "display_name": "Euro", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "GBP", "display_name": "Pound sterling", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "AED", "display_name": "UAE dirham", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "TRY", "display_name": "Turkish lira", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "CNY", "display_name": "Chinese yuan", "currency_kind": "iso4217",
         "minor_unit_digits": 2, "is_active": True},
        {"code": "JPY", "display_name": "Japanese yen", "currency_kind": "iso4217",
         "minor_unit_digits": 0, "is_active": True},
        {"code": "KWD", "display_name": "Kuwaiti dinar", "currency_kind": "iso4217",
         "minor_unit_digits": 3, "is_active": True},
    ])

    op.create_table(
        "organization_currencies",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("organization_id", sa.String(length=36),
                  sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("currency_code", sa.String(length=12),
                  sa.ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "currency_code", name="uq_org_currency_code"),
    )
    op.create_index("ix_organization_currencies_organization_id",
                    "organization_currencies", ["organization_id"])

    op.create_table(
        "organization_financial_settings",
        sa.Column("organization_id", sa.String(length=36),
                  sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("base_currency_code", sa.String(length=12),
                  sa.ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False),
        sa.Column("rounding_mode", sa.String(length=24), nullable=False, server_default="ROUND_HALF_UP"),
        sa.Column("updated_by", sa.String(length=36),
                  sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "rounding_mode IN ('ROUND_HALF_UP', 'ROUND_HALF_EVEN', 'ROUND_DOWN')",
            name="ck_org_financial_rounding_mode",
        ),
    )

    op.create_table(
        "exchange_rates",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("organization_id", sa.String(length=36),
                  sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("base_currency_code", sa.String(length=12),
                  sa.ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False),
        sa.Column("quote_currency_code", sa.String(length=12),
                  sa.ForeignKey("currencies.code", ondelete="RESTRICT"), nullable=False),
        sa.Column("rate", sa.Numeric(30, 12), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_code", sa.String(length=80), nullable=False, server_default="manual"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("created_by", sa.String(length=36),
                  sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("approved_by", sa.String(length=36),
                  sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("rate > 0", name="ck_exchange_rate_positive"),
        sa.CheckConstraint(
            "base_currency_code <> quote_currency_code OR rate = 1",
            name="ck_exchange_rate_identity_pair",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'approved', 'rejected')",
            name="ck_exchange_rate_status",
        ),
        sa.UniqueConstraint(
            "organization_id", "base_currency_code", "quote_currency_code",
            "effective_at", "source_code", name="uq_exchange_rate_org_pair_time_source",
        ),
    )
    op.create_index(
        "ix_exchange_rate_org_pair_effective", "exchange_rates",
        ["organization_id", "base_currency_code", "quote_currency_code", "effective_at"],
    )

    op.execute("""
        CREATE OR REPLACE FUNCTION sana_protect_approved_exchange_rate()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'INSERT' OR TG_OP = 'UPDATE' THEN
            IF NOT EXISTS (SELECT 1 FROM organization_currencies WHERE organization_id = NEW.organization_id AND currency_code = NEW.base_currency_code AND is_enabled IS TRUE)
               OR NOT EXISTS (SELECT 1 FROM organization_currencies WHERE organization_id = NEW.organization_id AND currency_code = NEW.quote_currency_code AND is_enabled IS TRUE) THEN
              RAISE EXCEPTION 'Both currencies must be enabled for this organization before recording an exchange rate';
            END IF;
          END IF;
          IF TG_OP = 'DELETE' THEN
            IF OLD.status = 'approved' THEN
              RAISE EXCEPTION 'Approved exchange rates are immutable';
            END IF;
            RETURN OLD;
          END IF;
          IF TG_OP = 'INSERT' THEN
            IF NEW.status = 'approved' AND
               (NEW.approved_by IS NULL OR NEW.approved_at IS NULL OR
                NEW.approved_by IS NOT DISTINCT FROM NEW.created_by) THEN
              RAISE EXCEPTION 'Approving an exchange rate requires an independent approver and timestamp';
            END IF;
            RETURN NEW;
          END IF;
          IF OLD.status = 'approved' THEN
            RAISE EXCEPTION 'Approved exchange rates are immutable';
          END IF;
          IF NEW.status = 'approved' AND
             (NEW.approved_by IS NULL OR NEW.approved_at IS NULL OR
              NEW.approved_by IS NOT DISTINCT FROM NEW.created_by) THEN
            RAISE EXCEPTION 'Approving an exchange rate requires an independent approver and timestamp';
          END IF;
          RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER trg_exchange_rate_immutable
        BEFORE INSERT OR UPDATE OR DELETE ON exchange_rates
        FOR EACH ROW EXECUTE FUNCTION sana_protect_approved_exchange_rate();
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION sana_validate_org_financial_settings()
        RETURNS trigger LANGUAGE plpgsql AS $sana$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            IF EXISTS (SELECT 1 FROM journal_entries WHERE organization_id = OLD.organization_id AND status = 'posted') THEN
              RAISE EXCEPTION 'Base-currency settings cannot be deleted after posting begins';
            END IF;
            RETURN OLD;
          END IF;
          IF TG_OP = 'INSERT' AND EXISTS (
            SELECT 1 FROM journal_entries WHERE organization_id = NEW.organization_id AND status = 'posted'
          ) THEN
            RAISE EXCEPTION 'Base currency must be configured before the first posted journal entry';
          END IF;
          IF NOT EXISTS (
            SELECT 1 FROM organization_currencies
            WHERE organization_id = NEW.organization_id AND currency_code = NEW.base_currency_code AND is_enabled IS TRUE
          ) THEN
            RAISE EXCEPTION 'The organization base currency must be explicitly enabled';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF NEW.base_currency_code IS DISTINCT FROM OLD.base_currency_code AND EXISTS (
              SELECT 1 FROM journal_entries WHERE organization_id = OLD.organization_id AND status = 'posted'
            ) THEN
              RAISE EXCEPTION 'Base currency cannot be changed after posting begins';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $sana$;
    """)
    op.execute("""
        CREATE TRIGGER trg_org_financial_settings_guard
        BEFORE INSERT OR UPDATE OR DELETE ON organization_financial_settings
        FOR EACH ROW EXECUTE FUNCTION sana_validate_org_financial_settings();
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION sana_protect_enabled_base_currency()
        RETURNS trigger LANGUAGE plpgsql AS $sana$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            IF EXISTS (
              SELECT 1 FROM organization_financial_settings
              WHERE organization_id = OLD.organization_id AND base_currency_code = OLD.currency_code
            ) THEN
              RAISE EXCEPTION 'The active base currency cannot be disabled or removed';
            END IF;
            RETURN OLD;
          END IF;
          IF NEW.is_enabled IS FALSE AND EXISTS (
            SELECT 1 FROM organization_financial_settings
            WHERE organization_id = OLD.organization_id AND base_currency_code = OLD.currency_code
          ) THEN
            RAISE EXCEPTION 'The active base currency cannot be disabled or removed';
          END IF;
          RETURN NEW;
        END;
        $sana$;
    """)
    op.execute("""
        CREATE TRIGGER trg_org_currency_base_protection
        BEFORE UPDATE OR DELETE ON organization_currencies
        FOR EACH ROW EXECUTE FUNCTION sana_protect_enabled_base_currency();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_exchange_rate_immutable ON exchange_rates")
    op.execute("DROP TRIGGER IF EXISTS trg_org_currency_base_protection ON organization_currencies")
    op.execute("DROP FUNCTION IF EXISTS sana_protect_enabled_base_currency()")
    op.execute("DROP TRIGGER IF EXISTS trg_org_financial_settings_guard ON organization_financial_settings")
    op.execute("DROP FUNCTION IF EXISTS sana_validate_org_financial_settings()")
    op.execute("DROP FUNCTION IF EXISTS sana_protect_approved_exchange_rate()")
    op.drop_index("ix_exchange_rate_org_pair_effective", table_name="exchange_rates")
    op.drop_table("exchange_rates")
    op.drop_table("organization_financial_settings")
    op.drop_index("ix_organization_currencies_organization_id", table_name="organization_currencies")
    op.drop_table("organization_currencies")
    op.drop_table("currencies")
