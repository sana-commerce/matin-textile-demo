-- SANA Accounting Core — PostgreSQL baseline migration
-- Version: 0001 | Status: foundational schema; posting rules enforced by application service.
-- Amounts are stored as integer minor units (no floating point).
BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS sana_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(160) NOT NULL,
    base_currency CHAR(3) NOT NULL,
    fiscal_year_label VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','closed','locked')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_instance_id, code, fiscal_year_label)
);

CREATE TABLE IF NOT EXISTS sana_account (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    parent_id UUID NULL REFERENCES sana_account(id),
    code VARCHAR(40) NOT NULL,
    name VARCHAR(180) NOT NULL,
    account_class VARCHAR(20) NOT NULL
        CHECK (account_class IN ('asset','liability','equity','income','expense')),
    normal_balance CHAR(1) NOT NULL CHECK (normal_balance IN ('D','C')),
    is_control BOOLEAN NOT NULL DEFAULT false,
    is_reconcilable BOOLEAN NOT NULL DEFAULT false,
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id, code),
    CHECK (parent_id IS NULL OR parent_id <> id)
);

CREATE TABLE IF NOT EXISTS sana_fiscal_period (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    code VARCHAR(24) NOT NULL,
    starts_on DATE NOT NULL,
    ends_on DATE NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','closed','locked')),
    UNIQUE (ledger_id, code),
    CHECK (ends_on >= starts_on)
);

CREATE TABLE IF NOT EXISTS sana_journal (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    fiscal_period_id UUID NOT NULL REFERENCES sana_fiscal_period(id),
    journal_no BIGINT NOT NULL,
    journal_date DATE NOT NULL,
    source_module VARCHAR(60) NOT NULL,
    source_type VARCHAR(60),
    source_id UUID,
    description TEXT NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','posted','reversed')),
    idempotency_key VARCHAR(120),
    created_by UUID,
    posted_by UUID,
    posted_at TIMESTAMPTZ,
    reverses_journal_id UUID NULL REFERENCES sana_journal(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id, journal_no),
    UNIQUE (ledger_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS sana_journal_line (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    journal_id UUID NOT NULL REFERENCES sana_journal(id) ON DELETE RESTRICT,
    line_no INTEGER NOT NULL,
    account_id UUID NOT NULL REFERENCES sana_account(id),
    party_id UUID,
    organization_unit_id UUID,
    currency CHAR(3) NOT NULL,
    debit_minor NUMERIC(20,0) NOT NULL DEFAULT 0,
    credit_minor NUMERIC(20,0) NOT NULL DEFAULT 0,
    base_debit_minor NUMERIC(20,0) NOT NULL DEFAULT 0,
    base_credit_minor NUMERIC(20,0) NOT NULL DEFAULT 0,
    exchange_rate NUMERIC(24,10) NOT NULL DEFAULT 1,
    memo TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (journal_id, line_no),
    CHECK (debit_minor >= 0 AND credit_minor >= 0),
    CHECK ((debit_minor = 0) <> (credit_minor = 0)),
    CHECK (base_debit_minor >= 0 AND base_credit_minor >= 0),
    CHECK ((base_debit_minor = 0) <> (base_credit_minor = 0)),
    CHECK (exchange_rate > 0)
);

CREATE TABLE IF NOT EXISTS sana_financial_account (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    code VARCHAR(40) NOT NULL,
    title VARCHAR(160) NOT NULL,
    account_kind VARCHAR(20) NOT NULL
        CHECK (account_kind IN ('cash','bank','pos_clearing','employee_funds','owner_funds','cheque_custody','other')),
    gl_account_id UUID NOT NULL REFERENCES sana_account(id),
    currency CHAR(3) NOT NULL,
    holder_party_id UUID,
    is_active BOOLEAN NOT NULL DEFAULT true,
    UNIQUE (ledger_id, code)
);

CREATE TABLE IF NOT EXISTS sana_cash_transaction (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    financial_account_id UUID NOT NULL REFERENCES sana_financial_account(id),
    direction CHAR(1) NOT NULL CHECK (direction IN ('I','O')),
    amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor > 0),
    currency CHAR(3) NOT NULL,
    effective_date DATE NOT NULL,
    counterparty_party_id UUID,
    source_module VARCHAR(60) NOT NULL,
    source_type VARCHAR(60),
    source_id UUID,
    status VARCHAR(16) NOT NULL DEFAULT 'recorded'
        CHECK (status IN ('recorded','confirmed','voided')),
    journal_id UUID REFERENCES sana_journal(id),
    idempotency_key VARCHAR(120),
    memo TEXT,
    created_by UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (ledger_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS sana_settlement_allocation (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    cash_transaction_id UUID NOT NULL REFERENCES sana_cash_transaction(id),
    obligation_type VARCHAR(60) NOT NULL,
    obligation_id UUID NOT NULL,
    allocated_minor NUMERIC(20,0) NOT NULL CHECK (allocated_minor > 0),
    currency CHAR(3) NOT NULL,
    allocated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by UUID
);

CREATE TABLE IF NOT EXISTS sana_cheque (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    ledger_id UUID NOT NULL REFERENCES sana_ledger(id),
    cheque_number VARCHAR(80) NOT NULL,
    serial_number VARCHAR(80),
    bank_name VARCHAR(120),
    branch_name VARCHAR(120),
    account_owner_name VARCHAR(180),
    issuer_party_id UUID,
    received_from_party_id UUID,
    amount_minor NUMERIC(20,0) NOT NULL CHECK (amount_minor > 0),
    currency CHAR(3) NOT NULL,
    issue_date DATE,
    due_date DATE NOT NULL,
    current_holder_type VARCHAR(24) NOT NULL
        CHECK (current_holder_type IN ('business','bank','supplier','customer','employee','other')),
    current_holder_party_id UUID,
    custody_financial_account_id UUID REFERENCES sana_financial_account(id),
    status VARCHAR(24) NOT NULL DEFAULT 'in_custody'
        CHECK (status IN ('in_custody','endorsed','deposited','cleared','bounced','returned','replaced','cancelled')),
    replaces_cheque_id UUID REFERENCES sana_cheque(id),
    memo TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sana_cheque_event (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    cheque_id UUID NOT NULL REFERENCES sana_cheque(id),
    event_type VARCHAR(32) NOT NULL
        CHECK (event_type IN ('received','custody_transfer','endorsed','deposited','cleared','bounced','returned','replacement_linked','cancelled')),
    event_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    from_holder_type VARCHAR(24),
    from_holder_party_id UUID,
    to_holder_type VARCHAR(24),
    to_holder_party_id UUID,
    related_party_id UUID,
    related_obligation_type VARCHAR(60),
    related_obligation_id UUID,
    related_cheque_id UUID REFERENCES sana_cheque(id),
    amount_minor NUMERIC(20,0),
    currency CHAR(3),
    reference_no VARCHAR(100),
    notes TEXT,
    actor_user_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_sana_journal_date ON sana_journal(ledger_id, journal_date);
CREATE INDEX IF NOT EXISTS ix_sana_journal_source ON sana_journal(source_module, source_type, source_id);
CREATE INDEX IF NOT EXISTS ix_sana_journal_line_account ON sana_journal_line(account_id, journal_id);
CREATE INDEX IF NOT EXISTS ix_sana_cash_date ON sana_cash_transaction(ledger_id, effective_date);
CREATE INDEX IF NOT EXISTS ix_sana_alloc_obligation ON sana_settlement_allocation(obligation_type, obligation_id);
CREATE INDEX IF NOT EXISTS ix_sana_cheque_due ON sana_cheque(ledger_id, due_date, status);
CREATE INDEX IF NOT EXISTS ix_sana_cheque_events ON sana_cheque_event(cheque_id, event_at);

COMMIT;
