"""Introduce canonical Party and Business foundation tables.

Revision ID: 0065_party_business_core
Revises: 0064_fiscal_period_permissions
"""
from alembic import op
import sqlalchemy as sa

revision = "0065_party_business_core"
down_revision = "0064_fiscal_period_permissions"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "parties",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("party_type", sa.String(24), nullable=False),
        sa.Column("canonical_name", sa.String(255), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("legacy_person_id", sa.String(36), sa.ForeignKey("people.id", ondelete="SET NULL"), unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("party_type IN ('person','legal_entity','government','other')", name="ck_party_type"),
        sa.CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_party_status"),
    )
    op.create_index("ix_parties_type_status", "parties", ["party_type", "status"])

    op.create_table(
        "party_persons",
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("first_name", sa.String(120)),
        sa.Column("last_name", sa.String(120)),
        sa.Column("date_of_birth", sa.Date()),
        sa.Column("preferred_language", sa.String(12)),
    )
    op.create_table(
        "party_legal_entities",
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("legal_form", sa.String(60)),
        sa.Column("registration_country", sa.String(2)),
        sa.Column("registration_date", sa.Date()),
    )
    op.create_table(
        "party_identifiers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("identifier_type", sa.String(40), nullable=False),
        sa.Column("identifier_value", sa.String(160), nullable=False),
        sa.Column("issuing_country", sa.String(2)),
        sa.Column("valid_from", sa.Date()),
        sa.Column("valid_until", sa.Date()),
        sa.Column("verification_status", sa.String(20), nullable=False, server_default="unverified"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("party_id", "identifier_type", "identifier_value", "issuing_country", name="uq_party_identifier_value"),
        sa.CheckConstraint("verification_status IN ('unverified','pending','verified','rejected','expired')", name="ck_party_identifier_verification"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_party_identifier_validity"),
    )
    op.create_index("ix_party_identifiers_party_id", "party_identifiers", ["party_id"])

    op.create_table(
        "party_names",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("language_code", sa.String(12), nullable=False, server_default="fa-IR"),
        sa.Column("name_type", sa.String(30), nullable=False, server_default="display"),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_party_names_party_id", "party_names", ["party_id"])
    op.create_index("ix_party_names_lookup", "party_names", ["party_id", "language_code", "name_type"])

    op.create_table(
        "party_contacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("contact_type", sa.String(24), nullable=False),
        sa.Column("contact_value", sa.String(255), nullable=False),
        sa.Column("label", sa.String(80)),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("contact_type IN ('phone','email','website','messaging','other')", name="ck_party_contact_type"),
    )
    op.create_index("ix_party_contacts_party_id", "party_contacts", ["party_id"])
    op.create_index("ix_party_contacts_value", "party_contacts", ["contact_type", "contact_value"])

    op.create_table(
        "party_addresses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("address_type", sa.String(24), nullable=False, server_default="main"),
        sa.Column("country_code", sa.String(2)),
        sa.Column("province", sa.String(120)),
        sa.Column("city", sa.String(120)),
        sa.Column("postal_code", sa.String(32)),
        sa.Column("address_line", sa.Text(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_party_addresses_party_id", "party_addresses", ["party_id"])

    op.create_table(
        "party_relationships",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("from_party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("to_party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("relationship_type", sa.String(40), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("from_party_id <> to_party_id", name="ck_party_relationship_not_self"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_party_relationship_validity"),
    )
    op.create_index("ix_party_relationships_from_party_id", "party_relationships", ["from_party_id"])
    op.create_index("ix_party_relationships_to_party_id", "party_relationships", ["to_party_id"])
    op.create_index("ix_party_relationship_type", "party_relationships", ["relationship_type", "from_party_id", "to_party_id"])

    op.create_table(
        "businesses",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_code", sa.String(80), nullable=False, unique=True),
        sa.Column("business_name", sa.String(255), nullable=False),
        sa.Column("business_type", sa.String(60), nullable=False),
        sa.Column("legal_party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="RESTRICT")),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("base_currency", sa.String(3), nullable=False, server_default="IRR"),
        sa.Column("default_language", sa.String(12), nullable=False, server_default="fa-IR"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_business_status"),
    )
    op.create_index("ix_businesses_status_type", "businesses", ["status", "business_type"])

    op.create_table(
        "business_organization_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("relationship_type", sa.String(40), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("business_id", "organization_id", "relationship_type", name="uq_business_org_link"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_business_org_link_validity"),
    )
    op.create_index("ix_business_org_links_org", "business_organization_links", ["organization_id"])

    op.create_table(
        "locations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("location_code", sa.String(80), unique=True),
        sa.Column("location_name", sa.String(180), nullable=False),
        sa.Column("location_type", sa.String(40), nullable=False, server_default="physical"),
        sa.Column("country_code", sa.String(2)),
        sa.Column("province", sa.String(120)),
        sa.Column("city", sa.String(120)),
        sa.Column("address_line", sa.Text()),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "business_branches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), sa.ForeignKey("businesses.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.String(36), sa.ForeignKey("locations.id", ondelete="RESTRICT")),
        sa.Column("branch_code", sa.String(60), nullable=False),
        sa.Column("branch_name", sa.String(180), nullable=False),
        sa.Column("branch_type", sa.String(40), nullable=False, server_default="general"),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("is_head_office", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("business_id", "branch_code", name="uq_business_branch_code"),
        sa.CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_business_branch_status"),
    )
    op.create_index("ix_business_branches_business_id", "business_branches", ["business_id"])


def downgrade():
    op.drop_table("business_branches")
    op.drop_table("locations")
    op.drop_table("business_organization_links")
    op.drop_table("businesses")
    op.drop_table("party_relationships")
    op.drop_table("party_addresses")
    op.drop_table("party_contacts")
    op.drop_table("party_names")
    op.drop_table("party_identifiers")
    op.drop_table("party_legal_entities")
    op.drop_table("party_persons")
    op.drop_table("parties")
