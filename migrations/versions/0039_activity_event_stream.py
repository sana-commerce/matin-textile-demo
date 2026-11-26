"""Extend audit events into the organization-scoped activity event stream."""
from alembic import op
import sqlalchemy as sa

revision = "0039_activity_event_stream"
down_revision = "0038_reporting_permissions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("audit_events", sa.Column(
        "branch_id", sa.String(36),
        sa.ForeignKey("branches.id", ondelete="SET NULL"),
    ))
    op.add_column("audit_events", sa.Column(
        "actor_type", sa.String(24), nullable=False, server_default="system"
    ))
    op.add_column("audit_events", sa.Column("actor_label", sa.String(180)))
    op.add_column("audit_events", sa.Column(
        "category", sa.String(60), nullable=False, server_default="general"
    ))
    op.add_column("audit_events", sa.Column(
        "severity", sa.String(16), nullable=False, server_default="info"
    ))
    op.add_column("audit_events", sa.Column(
        "outcome", sa.String(20), nullable=False, server_default="success"
    ))
    op.add_column("audit_events", sa.Column(
        "source", sa.String(40), nullable=False, server_default="application"
    ))
    op.add_column("audit_events", sa.Column("correlation_id", sa.String(80)))
    op.add_column("audit_events", sa.Column("request_id", sa.String(80)))
    op.add_column("audit_events", sa.Column("ip_address", sa.String(64)))
    op.add_column("audit_events", sa.Column("user_agent", sa.String(500)))
    op.add_column("audit_events", sa.Column("duration_ms", sa.BigInteger()))
    op.create_index("ix_audit_events_branch_id", "audit_events", ["branch_id"])
    op.create_index("ix_audit_events_actor_type", "audit_events", ["actor_type"])
    op.create_index("ix_audit_events_category", "audit_events", ["category"])
    op.create_index("ix_audit_events_outcome", "audit_events", ["outcome"])
    op.create_index("ix_audit_events_correlation_id", "audit_events", ["correlation_id"])
    op.create_index("ix_audit_events_request_id", "audit_events", ["request_id"])
    op.create_index(
        "ix_audit_events_org_time", "audit_events",
        ["organization_id", "occurred_at"]
    )
    # Activity history is append-only: corrections are new events, never edits.
    op.execute("""
        CREATE OR REPLACE FUNCTION sana_prevent_audit_event_mutation()
        RETURNS trigger AS $
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $ LANGUAGE plpgsql
    """)
    op.execute("""
        CREATE TRIGGER trg_audit_events_append_only
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION sana_prevent_audit_event_mutation()
    """)
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.String(36)),
        sa.column("code", sa.String(120)),
        sa.column("title", sa.String(180)),
    )
    op.bulk_insert(permissions, [
        {"id": "sana-perm-events-view", "code": "events.view", "title": "View activity events"},
        {"id": "sana-perm-events-export", "code": "events.export", "title": "Export activity events"},
    ])


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_append_only ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS sana_prevent_audit_event_mutation()")
    op.execute(sa.text(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM permissions WHERE code IN ('events.view', 'events.export'))"
    ))
    op.execute(sa.text(
        "DELETE FROM permissions WHERE code IN ('events.view', 'events.export')"
    ))
    for name in (
        "ix_audit_events_org_time", "ix_audit_events_request_id",
        "ix_audit_events_correlation_id", "ix_audit_events_outcome",
        "ix_audit_events_category", "ix_audit_events_actor_type",
        "ix_audit_events_branch_id",
    ):
        op.drop_index(name, table_name="audit_events")
    for name in (
        "duration_ms", "user_agent", "ip_address", "request_id",
        "correlation_id", "source", "outcome", "severity", "category",
        "actor_label", "actor_type", "branch_id",
    ):
        op.drop_column("audit_events", name)
