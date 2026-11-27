"""Introduce fiscal calendars and bind posted journal entries to periods."""
from alembic import op, context
import sqlalchemy as sa
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import uuid
import jdatetime

revision = "0063_fiscal_periods"
down_revision = "0062_bank_recon_snapshot"
branch_labels = None
depends_on = None


def _id():
    return str(uuid.uuid4())


def upgrade():
    op.create_table(
        "fiscal_calendars",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("calendar_type", sa.String(20), nullable=False, server_default="gregorian"),
        sa.Column("timezone_name", sa.String(80), nullable=False, server_default="UTC"),
        sa.Column("year_start_month", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("year_start_day", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("organization_id", "code", name="uq_fiscal_calendar_org_code"),
        sa.CheckConstraint("calendar_type IN ('gregorian', 'jalali', 'custom')", name="ck_fiscal_calendar_type"),
        sa.CheckConstraint("year_start_month BETWEEN 1 AND 12", name="ck_fiscal_calendar_start_month"),
        sa.CheckConstraint("year_start_day BETWEEN 1 AND 31", name="ck_fiscal_calendar_start_day"),
    )
    op.create_index("ix_fiscal_calendars_organization_id", "fiscal_calendars", ["organization_id"])
    op.execute("""
        CREATE UNIQUE INDEX uq_fiscal_calendar_default_org
        ON fiscal_calendars (organization_id)
        WHERE is_default IS TRUE AND is_active IS TRUE
    """)

    op.create_table(
        "fiscal_periods",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("calendar_id", sa.String(36), sa.ForeignKey("fiscal_calendars.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("period_code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("period_type", sa.String(20), nullable=False, server_default="annual"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("close_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("closed_by", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("calendar_id", "period_code", name="uq_fiscal_period_calendar_code"),
        sa.CheckConstraint("start_date <= end_date", name="ck_fiscal_period_date_range"),
        sa.CheckConstraint("period_type IN ('monthly', 'quarterly', 'annual', 'opening', 'adjustment')", name="ck_fiscal_period_type"),
        sa.CheckConstraint("status IN ('open', 'soft_close', 'closing', 'closed', 'reopened')", name="ck_fiscal_period_status"),
        sa.CheckConstraint("version > 0", name="ck_fiscal_period_positive_version"),
        sa.CheckConstraint("close_version >= 0", name="ck_fiscal_period_close_version"),
    )
    op.create_index("ix_fiscal_periods_organization_id", "fiscal_periods", ["organization_id"])
    op.create_index("ix_fiscal_periods_calendar_id", "fiscal_periods", ["calendar_id"])

    op.create_table(
        "period_close_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("fiscal_period_id", sa.String(36), sa.ForeignKey("fiscal_periods.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("close_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("checks_json", sa.JSON(), nullable=False),
        sa.Column("trial_balance_json", sa.JSON(), nullable=False),
        sa.Column("snapshot_sha256", sa.String(64), nullable=False),
        sa.Column("requested_by", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("approved_by", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("fiscal_period_id", "close_version", name="uq_period_close_version"),
        sa.CheckConstraint("close_version > 0", name="ck_period_close_positive_version"),
        sa.CheckConstraint("status IN ('completed', 'failed')", name="ck_period_close_status"),
    )
    op.create_index("ix_period_close_runs_organization_id", "period_close_runs", ["organization_id"])
    op.create_index("ix_period_close_runs_fiscal_period_id", "period_close_runs", ["fiscal_period_id"])

    op.create_table(
        "period_reopen_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("fiscal_period_id", sa.String(36), sa.ForeignKey("fiscal_periods.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("close_run_id", sa.String(36), sa.ForeignKey("period_close_runs.id", ondelete="RESTRICT")),
        sa.Column("request_reason", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested_by", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("decided_by", sa.String(36), sa.ForeignKey("users.id", ondelete="RESTRICT")),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_period_reopen_status"),
    )
    op.create_index("ix_period_reopen_events_organization_id", "period_reopen_events", ["organization_id"])
    op.create_index("ix_period_reopen_events_fiscal_period_id", "period_reopen_events", ["fiscal_period_id"])

    op.add_column("journal_entries", sa.Column("fiscal_period_id", sa.String(36), nullable=True))
    op.add_column("journal_entries", sa.Column("posting_txid", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_journal_entries_fiscal_period_id_fiscal_periods",
        "journal_entries", "fiscal_periods", ["fiscal_period_id"], ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_journal_entries_fiscal_period_id", "journal_entries", ["fiscal_period_id"])
    op.add_column("journal_entries", sa.Column("posting_txid", sa.BigInteger(), nullable=True))

    # Backfill a default Gregorian annual calendar for every existing organization,
    # covering every historical journal year (or the current year if there are none).
    # Offline Alembic validation emits the DDL but cannot query historical rows.
    # The full organization/calendar/year backfill runs in online migration mode.
    if not context.is_offline_mode():
        connection = op.get_bind()
        organizations = connection.execute(sa.text(
            "SELECT id, COALESCE(default_locale, '') FROM organizations"
        )).all()
        now = datetime.now(timezone.utc)
        for organization_id, default_locale in organizations:
            is_persian = str(default_locale).lower().startswith("fa")
            timezone_name = "Asia/Tehran" if is_persian else "UTC"
            calendar_type = "jalali" if is_persian else "gregorian"
            local_today = now.astimezone(ZoneInfo(timezone_name)).date()
            min_date, max_date = connection.execute(sa.text("""
                SELECT MIN((entry_date AT TIME ZONE :timezone_name)::date),
                       MAX((entry_date AT TIME ZONE :timezone_name)::date)
                FROM journal_entries
                WHERE organization_id = :organization_id
            """), {"organization_id": organization_id, "timezone_name": timezone_name}).one()
            min_date = min_date or local_today
            max_date = max_date or local_today
            if is_persian:
                first_year = jdatetime.date.fromgregorian(date=min_date).year
                last_year = jdatetime.date.fromgregorian(date=max_date).year
            else:
                first_year, last_year = min_date.year, max_date.year
            calendar_id = _id()
            connection.execute(sa.text("""
                INSERT INTO fiscal_calendars
                (id, organization_id, code, name, calendar_type, timezone_name,
                 year_start_month, year_start_day, is_default, is_active, created_at, updated_at)
                VALUES (:id, :organization_id, 'DEFAULT', :name, :calendar_type,
                        :timezone_name, 1, 1, TRUE, TRUE, :now, :now)
            """), {
                "id": calendar_id, "organization_id": organization_id,
                "name": "تقویم مالی پیش‌فرض" if is_persian else "Default Gregorian Fiscal Calendar",
                "calendar_type": calendar_type, "timezone_name": timezone_name, "now": now,
            })
            for year in range(first_year, last_year + 1):
                for month in range(1, 13):
                    period_id = _id()
                    if is_persian:
                        start_date = jdatetime.date(year, month, 1).togregorian()
                        if month == 12:
                            next_start = jdatetime.date(year + 1, 1, 1).togregorian()
                        else:
                            next_start = jdatetime.date(year, month + 1, 1).togregorian()
                        end_date = next_start - timedelta(days=1)
                        code = f"{year:04d}-{month:02d}"
                        title = f"{year:04d}-{month:02d}"
                    else:
                        start_date = date(year, month, 1)
                        if month == 12:
                            next_start = date(year + 1, 1, 1)
                        else:
                            next_start = date(year, month + 1, 1)
                        end_date = next_start - timedelta(days=1)
                        code = f"{year:04d}-{month:02d}"
                        title = code
                    connection.execute(sa.text("""
                        INSERT INTO fiscal_periods
                        (id, organization_id, calendar_id, period_code, name, title, start_date, end_date,
                         period_type, status, version, close_version, created_at, updated_at)
                        VALUES (:id, :organization_id, :calendar_id, :code, :name, :title, :start_date, :end_date,
                                'monthly', 'open', 1, 0, :now, :now)
                    """), {
                        "id": period_id, "organization_id": organization_id, "calendar_id": calendar_id,
                        "code": code, "name": title, "title": title,
                        "start_date": start_date, "end_date": end_date, "now": now,
                    })
            connection.execute(sa.text("""
                UPDATE journal_entries AS entry
                SET fiscal_period_id = period.id
                FROM fiscal_periods AS period
                JOIN fiscal_calendars AS calendar ON calendar.id = period.calendar_id
                WHERE entry.organization_id = :organization_id
                  AND period.calendar_id = :calendar_id
                  AND (entry.entry_date AT TIME ZONE calendar.timezone_name)::date
                      BETWEEN period.start_date AND period.end_date
            """), {"organization_id": organization_id, "calendar_id": calendar_id})
    
        remaining = connection.execute(sa.text(
            "SELECT COUNT(*) FROM journal_entries WHERE fiscal_period_id IS NULL"
        )).scalar_one()
        if remaining:
            raise RuntimeError(f"Fiscal-period backfill left {remaining} journal entries unassigned.")


    op.alter_column("journal_entries", "fiscal_period_id", nullable=False)

    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_fiscal_period_organization()
    RETURNS trigger AS $org$
    DECLARE
        v_org_id varchar(36);
    BEGIN
        SELECT organization_id INTO v_org_id
        FROM fiscal_calendars WHERE id = NEW.calendar_id;
        IF v_org_id IS NULL OR v_org_id <> NEW.organization_id THEN
            RAISE EXCEPTION 'Fiscal period and calendar must belong to the same organization';
        END IF;
        RETURN NEW;
    END;
    $org$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_fiscal_period_organization_guard
    BEFORE INSERT OR UPDATE OF organization_id, calendar_id
    ON fiscal_periods
    FOR EACH ROW EXECUTE FUNCTION sana_guard_fiscal_period_organization();
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_fiscal_period_overlap()
    RETURNS trigger AS $$
    BEGIN
        PERFORM pg_advisory_xact_lock(hashtextextended(NEW.calendar_id, 0));
        IF EXISTS (
            SELECT 1 FROM fiscal_periods AS p
            WHERE p.calendar_id = NEW.calendar_id
              AND p.id IS DISTINCT FROM NEW.id
              AND daterange(p.start_date, p.end_date, '[]')
                  && daterange(NEW.start_date, NEW.end_date, '[]')
        ) THEN
            RAISE EXCEPTION 'Fiscal periods may not overlap within a calendar';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_fiscal_periods_no_overlap
    BEFORE INSERT OR UPDATE OF calendar_id, start_date, end_date
    ON fiscal_periods
    FOR EACH ROW EXECUTE FUNCTION sana_guard_fiscal_period_overlap();
    """)

    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_journal_entry_fiscal_period()
    RETURNS trigger AS $$
    DECLARE
        v_org_id varchar(36);
        v_timezone varchar(80);
        v_start date;
        v_end date;
        v_status varchar(20);
        v_entry_date date;
    BEGIN
        IF TG_OP = 'DELETE' THEN
            IF OLD.status = 'posted' THEN
                RAISE EXCEPTION 'Posted journal entries cannot be deleted; use a reversal entry';
            END IF;
            RETURN OLD;
        END IF;
        IF TG_OP = 'UPDATE' AND OLD.status = 'posted' THEN
            IF NEW.status <> 'posted'
               OR NEW.organization_id IS DISTINCT FROM OLD.organization_id
               OR NEW.branch_id IS DISTINCT FROM OLD.branch_id
               OR NEW.entry_date IS DISTINCT FROM OLD.entry_date
               OR NEW.fiscal_period_id IS DISTINCT FROM OLD.fiscal_period_id
               OR NEW.entry_no IS DISTINCT FROM OLD.entry_no
               OR NEW.description IS DISTINCT FROM OLD.description
               OR NEW.source_type IS DISTINCT FROM OLD.source_type
               OR NEW.source_id IS DISTINCT FROM OLD.source_id
               OR NEW.posted_at IS DISTINCT FROM OLD.posted_at
               OR NEW.created_by IS DISTINCT FROM OLD.created_by
               OR NEW.posting_txid IS DISTINCT FROM OLD.posting_txid THEN
                RAISE EXCEPTION 'Posted journal entries are immutable; use a reversal or adjustment entry';
            END IF;
        END IF;

        IF NEW.status = 'posted' THEN
            IF TG_OP = 'INSERT' THEN
                NEW.posting_txid := txid_current();
            ELSIF OLD.status IS DISTINCT FROM 'posted' THEN
                NEW.posting_txid := txid_current();
            END IF;
            IF NEW.fiscal_period_id IS NULL THEN
                SELECT p.id INTO NEW.fiscal_period_id
                FROM fiscal_periods AS p
                JOIN fiscal_calendars AS c ON c.id = p.calendar_id
                WHERE c.organization_id = NEW.organization_id
                  AND c.is_default IS TRUE AND c.is_active IS TRUE
                  AND (NEW.entry_date AT TIME ZONE c.timezone_name)::date
                      BETWEEN p.start_date AND p.end_date
                LIMIT 2;
                IF NEW.fiscal_period_id IS NULL THEN
                    RAISE EXCEPTION 'No fiscal period covers this journal entry date';
                END IF;
            END IF;

            SELECT c.organization_id, c.timezone_name, p.start_date, p.end_date
            INTO v_org_id, v_timezone, v_start, v_end
            FROM fiscal_periods AS p
            JOIN fiscal_calendars AS c ON c.id = p.calendar_id
            WHERE p.id = NEW.fiscal_period_id;

            IF v_org_id IS NULL OR v_org_id <> NEW.organization_id THEN
                RAISE EXCEPTION 'Journal entry fiscal period belongs to another organization';
            END IF;
            v_entry_date := (NEW.entry_date AT TIME ZONE v_timezone)::date;
            IF v_entry_date < v_start OR v_entry_date > v_end THEN
                RAISE EXCEPTION 'Journal entry date falls outside its fiscal period';
            END IF;

            SELECT status INTO v_status
            FROM fiscal_periods
            WHERE id = NEW.fiscal_period_id
            FOR SHARE;
            IF v_status NOT IN ('open', 'reopened') THEN
                RAISE EXCEPTION 'Fiscal period is not open for posting';
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_journal_entries_fiscal_period_guard
    BEFORE INSERT OR UPDATE OR DELETE ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION sana_guard_journal_entry_fiscal_period();
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_journal_line_fiscal_period()
    RETURNS trigger AS $$
    DECLARE
        v_status varchar(20);
        v_entry_status varchar(20);
        v_period_id varchar(36);
        v_posting_txid bigint;
    BEGIN
        IF TG_OP = 'UPDATE' OR TG_OP = 'DELETE' THEN
            SELECT status INTO v_entry_status FROM journal_entries WHERE id = OLD.journal_entry_id;
            IF v_entry_status = 'posted' THEN
                RAISE EXCEPTION 'Posted journal lines are immutable; use a reversal or adjustment entry';
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
        END IF;
        SELECT je.status, je.fiscal_period_id, je.posting_txid
        INTO v_entry_status, v_period_id, v_posting_txid
        FROM journal_entries AS je WHERE je.id = NEW.journal_entry_id;
        IF v_entry_status = 'posted' THEN
            IF v_posting_txid IS NULL OR v_posting_txid <> txid_current() THEN
                RAISE EXCEPTION 'Posted journal lines may only be inserted in the original posting transaction';
            END IF;
            SELECT status INTO v_status FROM fiscal_periods WHERE id = v_period_id FOR SHARE;
            IF v_status NOT IN ('open', 'reopened') THEN
                RAISE EXCEPTION 'Fiscal period is not open for journal-line changes';
            END IF;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_journal_lines_fiscal_period_guard
    BEFORE INSERT OR UPDATE OR DELETE ON journal_lines
    FOR EACH ROW EXECUTE FUNCTION sana_guard_journal_line_fiscal_period();
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_fiscal_period_definition()
    RETURNS trigger AS $$
    BEGIN
        IF EXISTS (SELECT 1 FROM journal_entries WHERE fiscal_period_id = OLD.id)
           AND (NEW.calendar_id IS DISTINCT FROM OLD.calendar_id
             OR NEW.start_date IS DISTINCT FROM OLD.start_date
             OR NEW.end_date IS DISTINCT FROM OLD.end_date) THEN
            RAISE EXCEPTION 'Fiscal period dates and calendar are immutable after journal assignment';
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_fiscal_period_definition_guard
    BEFORE UPDATE ON fiscal_periods
    FOR EACH ROW EXECUTE FUNCTION sana_guard_fiscal_period_definition();
    """)


    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_fiscal_period_state()
    RETURNS trigger AS $state$
    BEGIN
        IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'open' OR NEW.close_version <> 0 THEN
                RAISE EXCEPTION 'New fiscal periods must begin open and unclosed';
            END IF;
            RETURN NEW;
        END IF;
        IF NEW.status = 'closed' AND OLD.status <> 'closed' THEN
            IF NEW.close_version <> OLD.close_version + 1 OR NOT EXISTS (
                SELECT 1 FROM period_close_runs AS run
                WHERE run.fiscal_period_id = OLD.id
                  AND run.close_version = NEW.close_version
                  AND run.status = 'completed'
                  AND run.completed_at IS NOT NULL
                  AND run.requested_by IS NOT NULL
                  AND run.approved_by IS NOT NULL
                  AND run.requested_by <> run.approved_by
            ) THEN
                RAISE EXCEPTION 'A completed independently approved close run is required';
            END IF;
        ELSIF OLD.status = 'closed' AND NEW.status = 'reopened' THEN
            IF NOT EXISTS (
                SELECT 1 FROM period_reopen_events AS event
                WHERE event.fiscal_period_id = OLD.id
                  AND event.status = 'approved'
                  AND event.decided_by IS NOT NULL
                  AND event.decided_at IS NOT NULL
                  AND event.decided_by <> event.requested_by
                  AND event.close_run_id = (
                      SELECT run.id FROM period_close_runs AS run
                      WHERE run.fiscal_period_id = OLD.id
                        AND run.close_version = OLD.close_version
                  )
            ) THEN
                RAISE EXCEPTION 'An independently approved reopen event is required';
            END IF;
        ELSIF OLD.status = 'closed' AND NEW.status <> 'closed' THEN
            RAISE EXCEPTION 'Closed fiscal periods must use the approved reopen workflow';
        END IF;
        RETURN NEW;
    END;
    $state$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_fiscal_period_state_guard
    BEFORE INSERT OR UPDATE OF status, close_version ON fiscal_periods
    FOR EACH ROW EXECUTE FUNCTION sana_guard_fiscal_period_state();
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_period_close_run_immutable()
    RETURNS trigger AS $close$
    DECLARE
        v_org_id varchar(36);
    BEGIN
        IF TG_OP = 'INSERT' THEN
            SELECT organization_id INTO v_org_id
            FROM fiscal_periods WHERE id = NEW.fiscal_period_id;
            IF v_org_id IS NULL OR v_org_id <> NEW.organization_id THEN
                RAISE EXCEPTION 'Period close run must belong to its fiscal period organization';
            END IF;
            IF NEW.status = 'completed' AND (
                NEW.requested_by IS NULL OR NEW.approved_by IS NULL
                OR NEW.requested_by = NEW.approved_by OR NEW.completed_at IS NULL
            ) THEN
                RAISE EXCEPTION 'Completed period close requires independent approval';
            END IF;
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Period close runs are immutable';
    END;
    $close$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_period_close_runs_immutable
    BEFORE INSERT OR UPDATE OR DELETE ON period_close_runs
    FOR EACH ROW EXECUTE FUNCTION sana_guard_period_close_run_immutable();
    """)
    op.execute("""
    CREATE OR REPLACE FUNCTION sana_guard_period_reopen_event()
    RETURNS trigger AS $reopen$
    DECLARE
        v_org_id varchar(36);
        v_close_period_id varchar(36);
    BEGIN
        IF TG_OP = 'INSERT' THEN
            SELECT organization_id INTO v_org_id
            FROM fiscal_periods WHERE id = NEW.fiscal_period_id;
            IF v_org_id IS NULL OR v_org_id <> NEW.organization_id THEN
                RAISE EXCEPTION 'Period reopen event must belong to its fiscal period organization';
            END IF;
            IF NEW.close_run_id IS NOT NULL THEN
                SELECT fiscal_period_id INTO v_close_period_id
                FROM period_close_runs WHERE id = NEW.close_run_id;
                IF v_close_period_id IS DISTINCT FROM NEW.fiscal_period_id THEN
                    RAISE EXCEPTION 'Period reopen event must reference a close run for the same period';
                END IF;
            END IF;
            IF NEW.status <> 'pending' OR length(trim(NEW.request_reason)) = 0 THEN
                RAISE EXCEPTION 'Period reopen events must begin pending with a reason';
            END IF;
            RETURN NEW;
        END IF;
        IF TG_OP = 'UPDATE' AND OLD.status = 'pending'
           AND NEW.status IN ('approved', 'rejected')
           AND NEW.organization_id = OLD.organization_id
           AND NEW.fiscal_period_id = OLD.fiscal_period_id
           AND NEW.close_run_id IS NOT DISTINCT FROM OLD.close_run_id
           AND NEW.request_reason = OLD.request_reason
           AND NEW.requested_by = OLD.requested_by
           AND NEW.requested_at = OLD.requested_at
           AND NEW.decided_by IS NOT NULL
           AND NEW.decided_at IS NOT NULL
           AND NEW.decided_by <> NEW.requested_by THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'Period reopen events are append-only and may be decided only once';
    END;
    $reopen$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_period_reopen_events_append_only
    BEFORE INSERT OR UPDATE OR DELETE ON period_reopen_events
    FOR EACH ROW EXECUTE FUNCTION sana_guard_period_reopen_event();
    """)


def downgrade():
    op.execute("DROP TRIGGER IF EXISTS trg_period_reopen_events_append_only ON period_reopen_events")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_period_reopen_event()")
    op.execute("DROP TRIGGER IF EXISTS trg_period_close_runs_immutable ON period_close_runs")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_period_close_run_immutable()")
    op.execute("DROP TRIGGER IF EXISTS trg_fiscal_period_state_guard ON fiscal_periods")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_fiscal_period_state()")
    op.execute("DROP TRIGGER IF EXISTS trg_fiscal_period_definition_guard ON fiscal_periods")
    op.execute("DROP TRIGGER IF EXISTS trg_fiscal_period_organization_guard ON fiscal_periods")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_fiscal_period_organization()")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_fiscal_period_definition()")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_lines_fiscal_period_guard ON journal_lines")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_journal_line_fiscal_period()")
    op.execute("DROP TRIGGER IF EXISTS trg_journal_entries_fiscal_period_guard ON journal_entries")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_journal_entry_fiscal_period()")
    op.execute("DROP TRIGGER IF EXISTS trg_fiscal_periods_no_overlap ON fiscal_periods")
    op.execute("DROP FUNCTION IF EXISTS sana_guard_fiscal_period_overlap()")
    op.drop_column("journal_entries", "posting_txid")
    op.drop_index("ix_journal_entries_fiscal_period_id", table_name="journal_entries")
    op.drop_constraint("fk_journal_entries_fiscal_period_id_fiscal_periods", "journal_entries", type_="foreignkey")
    op.drop_column("journal_entries", "posting_txid")
    op.drop_column("journal_entries", "fiscal_period_id")
    op.drop_index("ix_period_reopen_events_fiscal_period_id", table_name="period_reopen_events")
    op.drop_index("ix_period_reopen_events_organization_id", table_name="period_reopen_events")
    op.drop_table("period_reopen_events")
    op.drop_index("ix_period_close_runs_fiscal_period_id", table_name="period_close_runs")
    op.drop_index("ix_period_close_runs_organization_id", table_name="period_close_runs")
    op.drop_table("period_close_runs")
    op.drop_index("ix_fiscal_periods_calendar_id", table_name="fiscal_periods")
    op.drop_table("fiscal_periods")
    op.execute("DROP INDEX IF EXISTS uq_fiscal_calendar_default_org")
    op.drop_index("ix_fiscal_calendars_organization_id", table_name="fiscal_calendars")
    op.drop_table("fiscal_calendars")
