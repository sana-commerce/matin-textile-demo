"""Add canonical Identity links, verification, authenticators and devices.

Revision ID: 0066_identity_security_core
Revises: 0065_party_business_core
"""
from alembic import op
import sqlalchemy as sa

revision = "0066_identity_security_core"
down_revision = "0065_party_business_core"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "identities",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_type", sa.String(24), nullable=False, server_default="human"),
        sa.Column("status", sa.String(24), nullable=False, server_default="active"),
        sa.Column("display_label", sa.String(180)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("identity_type IN ('human','service','system','external')", name="ck_identity_type"),
        sa.CheckConstraint("status IN ('active','inactive','suspended','archived')", name="ck_identity_status"),
    )
    op.create_index("ix_identities_type_status", "identities", ["identity_type", "status"])

    op.create_table(
        "identity_user_account_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, unique=True),
        sa.Column("link_status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("link_status IN ('active','suspended','revoked')", name="ck_identity_user_link_status"),
    )

    op.create_table(
        "identity_party_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("party_id", sa.String(36), sa.ForeignKey("parties.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("relationship_type", sa.String(40), nullable=False, server_default="represents"),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("valid_from", sa.DateTime(timezone=True)),
        sa.Column("valid_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("identity_id", "party_id", "relationship_type", name="uq_identity_party_link"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_until >= valid_from", name="ck_identity_party_link_validity"),
    )
    op.create_index("ix_identity_party_links_identity_id", "identity_party_links", ["identity_id"])
    op.create_index("ix_identity_party_links_party_id", "identity_party_links", ["party_id"])
    op.create_index("ix_identity_party_link_party", "identity_party_links", ["party_id", "relationship_type"])

    op.create_table(
        "identity_verifications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(24), nullable=False),
        sa.Column("destination_fingerprint", sa.String(128), nullable=False),
        sa.Column("verification_purpose", sa.String(40), nullable=False),
        sa.Column("challenge_hash", sa.String(128)),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("channel IN ('sms','email','totp','identity_provider','manual')", name="ck_identity_verification_channel"),
        sa.CheckConstraint("status IN ('pending','verified','expired','rejected','cancelled')", name="ck_identity_verification_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_identity_verification_attempts"),
    )
    op.create_index("ix_identity_verifications_identity_id", "identity_verifications", ["identity_id"])
    op.create_index("ix_identity_verification_expiry", "identity_verifications", ["status", "expires_at"])

    op.create_table(
        "identity_authenticators",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("authenticator_type", sa.String(32), nullable=False),
        sa.Column("provider_code", sa.String(80)),
        sa.Column("external_credential_id", sa.String(255)),
        sa.Column("secret_reference", sa.String(500)),
        sa.Column("public_metadata", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("authenticator_type IN ('password','totp','passkey','sms_otp','email_otp','oauth','sso','recovery_code')", name="ck_identity_authenticator_type"),
        sa.CheckConstraint("status IN ('active','locked','revoked','expired')", name="ck_identity_authenticator_status"),
    )
    op.create_index("ix_identity_authenticators_identity_id", "identity_authenticators", ["identity_id"])
    op.create_index("ix_identity_authenticator_lookup", "identity_authenticators", ["identity_id", "authenticator_type", "status"])

    op.create_table(
        "identity_recovery_methods",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("method_type", sa.String(24), nullable=False),
        sa.Column("destination_fingerprint", sa.String(128)),
        sa.Column("secret_reference", sa.String(500)),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("method_type IN ('email','sms','backup_codes','trusted_device','admin_assisted','external')", name="ck_identity_recovery_type"),
        sa.CheckConstraint("status IN ('active','disabled','revoked')", name="ck_identity_recovery_status"),
    )
    op.create_index("ix_identity_recovery_methods_identity_id", "identity_recovery_methods", ["identity_id"])

    op.create_table(
        "registered_devices",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("device_fingerprint", sa.String(128), nullable=False),
        sa.Column("device_label", sa.String(160)),
        sa.Column("platform", sa.String(40)),
        sa.Column("trusted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("identity_id", "device_fingerprint", name="uq_identity_device_fingerprint"),
        sa.CheckConstraint("status IN ('active','blocked','revoked')", name="ck_registered_device_status"),
    )
    op.create_index("ix_registered_devices_identity_id", "registered_devices", ["identity_id"])

    op.create_table(
        "identity_security_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("identity_id", sa.String(36), sa.ForeignKey("identities.id", ondelete="SET NULL")),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("event_code", sa.String(100), nullable=False),
        sa.Column("outcome", sa.String(20), nullable=False),
        sa.Column("source", sa.String(40), nullable=False, server_default="application"),
        sa.Column("ip_address", sa.String(64)),
        sa.Column("user_agent", sa.String(500)),
        sa.Column("correlation_id", sa.String(80)),
        sa.Column("details", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("outcome IN ('success','failure','blocked','challenged','unknown')", name="ck_identity_security_event_outcome"),
    )
    op.create_index("ix_identity_security_events_identity_id", "identity_security_events", ["identity_id"])
    op.create_index("ix_identity_security_events_user_id", "identity_security_events", ["user_id"])
    op.create_index("ix_identity_security_events_occurred_at", "identity_security_events", ["occurred_at"])
    op.create_index("ix_identity_security_event_code_time", "identity_security_events", ["event_code", "occurred_at"])


def downgrade():
    op.drop_table("identity_security_events")
    op.drop_table("registered_devices")
    op.drop_table("identity_recovery_methods")
    op.drop_table("identity_authenticators")
    op.drop_table("identity_verifications")
    op.drop_table("identity_party_links")
    op.drop_table("identity_user_account_links")
    op.drop_table("identities")
