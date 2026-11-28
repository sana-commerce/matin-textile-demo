-- SANA shared identity, independent business instances and scoped memberships.
-- Establishes shared identity/scope primitives; does not migrate legacy SQLite data.
BEGIN;

CREATE TABLE IF NOT EXISTS sana_business_instance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(60) NOT NULL UNIQUE,
    display_name VARCHAR(180) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','suspended','closed')),
    base_currency CHAR(3) NOT NULL,
    timezone VARCHAR(64) NOT NULL DEFAULT 'Asia/Tehran',
    default_language VARCHAR(8) NOT NULL DEFAULT 'fa',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (length(trim(code)) > 0),
    CHECK (length(trim(display_name)) > 0)
);

CREATE TABLE IF NOT EXISTS sana_user_identity (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    display_name VARCHAR(180) NOT NULL,
    email VARCHAR(254),
    normalized_email VARCHAR(254),
    phone_e164 VARCHAR(20),
    password_hash TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','locked','disabled','invited')),
    email_verified_at TIMESTAMPTZ,
    phone_verified_at TIMESTAMPTZ,
    last_authenticated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (length(trim(display_name)) > 0)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_user_email
    ON sana_user_identity(normalized_email) WHERE normalized_email IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_user_phone
    ON sana_user_identity(phone_e164) WHERE phone_e164 IS NOT NULL;

CREATE TABLE IF NOT EXISTS sana_role (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    code VARCHAR(60) NOT NULL UNIQUE,
    title VARCHAR(120) NOT NULL,
    is_system BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sana_permission (
    code VARCHAR(120) PRIMARY KEY,
    module_code VARCHAR(60) NOT NULL,
    description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sana_role_permission (
    role_id UUID NOT NULL REFERENCES sana_role(id) ON DELETE RESTRICT,
    permission_code VARCHAR(120) NOT NULL REFERENCES sana_permission(code) ON DELETE RESTRICT,
    PRIMARY KEY (role_id, permission_code)
);

CREATE TABLE IF NOT EXISTS sana_business_membership (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    user_id UUID NOT NULL REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    role_id UUID NOT NULL REFERENCES sana_role(id) ON DELETE RESTRICT,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','invited','suspended','revoked')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_instance_id, user_id),
    UNIQUE (id, user_id)
);
CREATE INDEX IF NOT EXISTS ix_sana_membership_user
    ON sana_business_membership(user_id, status);

CREATE TABLE IF NOT EXISTS sana_business_unit (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    parent_id UUID,
    code VARCHAR(60) NOT NULL,
    name VARCHAR(160) NOT NULL,
    unit_type VARCHAR(32) NOT NULL
        CHECK (unit_type IN ('head_office','branch','warehouse','factory','workshop','department','other')),
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_instance_id, code),
    UNIQUE (business_instance_id, id),
    FOREIGN KEY (business_instance_id, parent_id)
        REFERENCES sana_business_unit(business_instance_id, id) ON DELETE RESTRICT,
    CHECK (parent_id IS NULL OR parent_id <> id)
);

CREATE TABLE IF NOT EXISTS sana_auth_session (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    membership_id UUID NOT NULL,
    token_hash CHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMPTZ,
    user_agent_hash CHAR(64),
    ip_hash CHAR(64),
    FOREIGN KEY (membership_id, user_id)
        REFERENCES sana_business_membership(id, user_id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_sana_auth_session_user_expiry
    ON sana_auth_session(user_id, expires_at) WHERE revoked_at IS NULL;

-- Bind the existing accounting ledger and shared party registry to an instance.
-- Existing populated installations must backfill business IDs before validating.
ALTER TABLE sana_ledger
    ADD CONSTRAINT fk_sana_ledger_business_instance
    FOREIGN KEY (business_instance_id)
    REFERENCES sana_business_instance(id) ON DELETE RESTRICT
    NOT VALID;
ALTER TABLE sana_party
    ADD CONSTRAINT fk_sana_party_business_instance
    FOREIGN KEY (business_instance_id)
    REFERENCES sana_business_instance(id) ON DELETE RESTRICT
    NOT VALID;

CREATE INDEX IF NOT EXISTS ix_sana_ledger_business_status
    ON sana_ledger(business_instance_id, status);
CREATE INDEX IF NOT EXISTS ix_sana_party_business_name
    ON sana_party(business_instance_id, display_name);

COMMIT;
