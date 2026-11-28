BEGIN;

ALTER TABLE sana_obligation
 ADD COLUMN IF NOT EXISTS base_currency CHAR(3),
 ADD COLUMN IF NOT EXISTS amount_base_minor NUMERIC(20,0),
 ADD COLUMN IF NOT EXISTS settled_base_minor NUMERIC(20,0) NOT NULL DEFAULT 0,
 ADD COLUMN IF NOT EXISTS open_base_carrying_minor NUMERIC(20,0),
 ADD COLUMN IF NOT EXISTS currency_minor_unit_digits SMALLINT,
 ADD COLUMN IF NOT EXISTS base_currency_minor_unit_digits SMALLINT,
 ADD COLUMN IF NOT EXISTS exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 ADD COLUMN IF NOT EXISTS exchange_rate NUMERIC(30,12),
 ADD COLUMN IF NOT EXISTS fx_rounding_mode VARCHAR(24);

UPDATE sana_obligation o
 SET base_currency=l.base_currency,
     amount_base_minor=o.amount_minor,
     settled_base_minor=o.settled_minor,
     open_base_carrying_minor=o.amount_minor-o.settled_minor,
     currency_minor_unit_digits=cur.minor_unit_digits,
     base_currency_minor_unit_digits=cur.minor_unit_digits,
     exchange_rate=1
 FROM sana_ledger l
 JOIN sana_currency cur ON cur.code=l.base_currency
 WHERE l.id=o.ledger_id AND o.currency=l.base_currency
   AND o.amount_base_minor IS NULL;

ALTER TABLE sana_obligation
 ADD CONSTRAINT ck_sana_obligation_fx_snapshot CHECK (
   (amount_base_minor IS NULL OR amount_base_minor > 0) AND
   settled_base_minor >= 0 AND
   (open_base_carrying_minor IS NULL OR open_base_carrying_minor >= 0) AND
   (currency_minor_unit_digits IS NULL OR currency_minor_unit_digits BETWEEN 0 AND 4) AND
   (base_currency_minor_unit_digits IS NULL OR base_currency_minor_unit_digits BETWEEN 0 AND 4) AND
   (exchange_rate IS NULL OR exchange_rate > 0) AND
   (fx_rounding_mode IS NULL OR fx_rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN'))
 );

ALTER TABLE sana_ledger_account_mapping
 DROP CONSTRAINT IF EXISTS sana_ledger_account_mapping_mapping_code_check;
ALTER TABLE sana_ledger_account_mapping
 ADD CONSTRAINT sana_ledger_account_mapping_mapping_code_check CHECK (mapping_code IN (
   'accounts_receivable','accounts_payable','sales_revenue','purchase_expense',
   'inventory_asset','cost_of_goods_sold','sales_discount','purchase_discount',
   'output_tax_payable','input_tax_receivable',
   'fx_settlement_clearing','fx_realized_gain','fx_realized_loss',
   'fx_unrealized_gain','fx_unrealized_loss'
 ));

CREATE OR REPLACE FUNCTION sana_validate_ledger_account_mapping()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_class VARCHAR(20); v_control BOOLEAN; v_active BOOLEAN; v_expected VARCHAR(20);
BEGIN
 SELECT account_class,is_control,is_active INTO v_class,v_control,v_active
 FROM sana_account WHERE ledger_id=NEW.ledger_id AND id=NEW.account_id FOR KEY SHARE;
 IF NOT FOUND OR NOT v_active THEN
  RAISE EXCEPTION 'Mapped account must be active and belong to the selected ledger';
 END IF;
 v_expected := CASE NEW.mapping_code
  WHEN 'accounts_receivable' THEN 'asset'
  WHEN 'accounts_payable' THEN 'liability'
  WHEN 'sales_revenue' THEN 'income'
  WHEN 'purchase_expense' THEN 'expense'
  WHEN 'inventory_asset' THEN 'asset'
  WHEN 'cost_of_goods_sold' THEN 'expense'
  WHEN 'sales_discount' THEN 'expense'
  WHEN 'purchase_discount' THEN 'income'
  WHEN 'output_tax_payable' THEN 'liability'
  WHEN 'input_tax_receivable' THEN 'asset'
  WHEN 'fx_settlement_clearing' THEN 'asset'
  WHEN 'fx_realized_gain' THEN 'income'
  WHEN 'fx_realized_loss' THEN 'expense'
  WHEN 'fx_unrealized_gain' THEN 'income'
  WHEN 'fx_unrealized_loss' THEN 'expense'
 END;
 IF v_class <> v_expected THEN
  RAISE EXCEPTION 'Account class % is invalid for mapping % (expected %)',v_class,NEW.mapping_code,v_expected;
 END IF;
 IF NEW.mapping_code IN ('accounts_receivable','accounts_payable') AND NOT v_control THEN
  RAISE EXCEPTION 'Mapping % requires a control account',NEW.mapping_code;
 END IF;
 RETURN NEW;
END;
$$;

CREATE TABLE IF NOT EXISTS sana_fx_settlement (
 id UUID PRIMARY KEY,
 ledger_id UUID NOT NULL REFERENCES sana_ledger(id) ON DELETE RESTRICT,
 obligation_id UUID NOT NULL REFERENCES sana_obligation(id) ON DELETE RESTRICT,
 cash_transaction_id UUID NOT NULL UNIQUE REFERENCES sana_cash_transaction(id) ON DELETE RESTRICT,
 cash_journal_id UUID NOT NULL REFERENCES sana_journal(id) ON DELETE RESTRICT,
 settlement_journal_id UUID NOT NULL UNIQUE REFERENCES sana_journal(id) ON DELETE RESTRICT,
 direction VARCHAR(12) NOT NULL CHECK (direction IN ('receivable','payable')),
 obligation_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 settlement_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 base_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 obligation_amount_minor NUMERIC(20,0) NOT NULL CHECK (obligation_amount_minor > 0),
 settlement_amount_minor NUMERIC(20,0) NOT NULL CHECK (settlement_amount_minor > 0),
 carrying_base_minor NUMERIC(20,0) NOT NULL CHECK (carrying_base_minor > 0),
 settlement_base_minor NUMERIC(20,0) NOT NULL CHECK (settlement_base_minor > 0),
 realized_gain_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (realized_gain_minor >= 0),
 realized_loss_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (realized_loss_minor >= 0),
 obligation_exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 obligation_exchange_rate NUMERIC(30,12) NOT NULL CHECK (obligation_exchange_rate > 0),
 settlement_exchange_rate_id UUID REFERENCES sana_exchange_rate(id) ON DELETE RESTRICT,
 settlement_exchange_rate NUMERIC(30,12) NOT NULL CHECK (settlement_exchange_rate > 0),
 rounding_mode VARCHAR(24) NOT NULL CHECK (rounding_mode IN ('ROUND_HALF_UP','ROUND_HALF_EVEN','ROUND_DOWN')),
 effective_date DATE NOT NULL,
 idempotency_key VARCHAR(120) NOT NULL,
 created_by UUID,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (ledger_id,idempotency_key),
 CHECK (NOT (realized_gain_minor > 0 AND realized_loss_minor > 0))
);
CREATE INDEX IF NOT EXISTS ix_sana_fx_settlement_obligation
 ON sana_fx_settlement(ledger_id,obligation_id,effective_date);

CREATE OR REPLACE FUNCTION sana_apply_fx_settlement()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
 v_ledger_base CHAR(3); v_obligation_currency CHAR(3); v_party UUID;
 v_direction VARCHAR(12); v_amount NUMERIC(20,0); v_settled NUMERIC(20,0);
 v_open_base NUMERIC(20,0); v_obligation_base CHAR(3);
 v_obligation_rate NUMERIC(30,12); v_obligation_rate_id UUID;
 v_cash_ledger UUID; v_cash_direction CHAR(1); v_cash_currency CHAR(3);
 v_cash_amount NUMERIC(20,0); v_cash_status VARCHAR(16); v_cash_party UUID;
 v_cash_journal UUID; v_cash_journal_status VARCHAR(16);
 v_cash_journal_source_type VARCHAR(60); v_cash_journal_source_id UUID;
 v_settlement_journal_ledger UUID; v_settlement_journal_status VARCHAR(16);
 v_settlement_journal_source_type VARCHAR(60); v_settlement_journal_source_id UUID;
 v_cash_source_type VARCHAR(60); v_cash_source_id UUID;
 v_rate NUMERIC(30,12); v_base_sum NUMERIC(20,0);
BEGIN
 SELECT base_currency INTO v_ledger_base FROM sana_ledger
  WHERE id=NEW.ledger_id AND status='open' FOR UPDATE;
 IF NOT FOUND OR NEW.base_currency <> v_ledger_base THEN
  RAISE EXCEPTION 'FX settlement requires the ledger base currency';
 END IF;
 SELECT direction,currency,party_id,amount_minor,settled_minor,open_base_carrying_minor,
        base_currency,exchange_rate,exchange_rate_id
 INTO v_direction,v_obligation_currency,v_party,v_amount,v_settled,v_open_base,
      v_obligation_base,v_obligation_rate,v_obligation_rate_id
 FROM sana_obligation WHERE id=NEW.obligation_id AND ledger_id=NEW.ledger_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Obligation does not belong to this ledger'; END IF;
 IF v_obligation_currency <> NEW.obligation_currency OR v_direction <> NEW.direction THEN
  RAISE EXCEPTION 'FX settlement obligation identity mismatch';
 END IF;
 IF v_obligation_base IS DISTINCT FROM v_ledger_base OR v_open_base IS NULL
    OR v_obligation_rate IS NULL THEN
  RAISE EXCEPTION 'Obligation is missing a complete base-currency carrying snapshot';
 END IF;
 IF NEW.obligation_amount_minor > v_amount-v_settled
    OR NEW.carrying_base_minor > v_open_base THEN
  RAISE EXCEPTION 'FX settlement exceeds the remaining obligation';
 END IF;
 IF (NEW.obligation_currency=v_ledger_base AND
     (NEW.obligation_exchange_rate_id IS NOT NULL OR NEW.obligation_exchange_rate<>1))
    OR (NEW.obligation_currency<>v_ledger_base AND
     (NEW.obligation_exchange_rate_id IS DISTINCT FROM v_obligation_rate_id
      OR NEW.obligation_exchange_rate IS DISTINCT FROM v_obligation_rate)) THEN
  RAISE EXCEPTION 'Obligation FX snapshot differs from the original approved invoice snapshot';
 END IF;

 SELECT ledger_id,direction,currency,amount_minor,status,counterparty_party_id,
        journal_id,source_type,source_id
 INTO v_cash_ledger,v_cash_direction,v_cash_currency,v_cash_amount,v_cash_status,
      v_cash_party,v_cash_journal,v_cash_source_type,v_cash_source_id
 FROM sana_cash_transaction WHERE id=NEW.cash_transaction_id FOR UPDATE;
 IF NOT FOUND OR v_cash_ledger<>NEW.ledger_id OR v_cash_status<>'confirmed'
    OR v_cash_currency<>NEW.settlement_currency
    OR v_cash_amount<>NEW.settlement_amount_minor
    OR v_cash_party IS DISTINCT FROM v_party
    OR v_cash_source_type<>'fx_settlement' OR v_cash_source_id<>NEW.id
    OR (NEW.direction='receivable' AND v_cash_direction<>'I')
    OR (NEW.direction='payable' AND v_cash_direction<>'O') THEN
  RAISE EXCEPTION 'Cash transaction does not match the FX settlement snapshot';
 END IF;
 IF v_cash_journal IS DISTINCT FROM NEW.cash_journal_id THEN
  RAISE EXCEPTION 'Cash journal link does not match cash transaction';
 END IF;
 SELECT status,source_type,source_id INTO v_cash_journal_status,v_cash_journal_source_type,v_cash_journal_source_id FROM sana_journal
  WHERE id=NEW.cash_journal_id AND ledger_id=NEW.ledger_id;
 IF v_cash_journal_status IS DISTINCT FROM 'posted' OR v_cash_journal_source_type IS DISTINCT FROM 'cash_transaction'
    OR v_cash_journal_source_id IS DISTINCT FROM NEW.cash_transaction_id THEN
  RAISE EXCEPTION 'Cash journal must already be posted';
 END IF;
 SELECT COALESCE(SUM(base_debit_minor+base_credit_minor),0)/2
 INTO v_base_sum FROM sana_journal_line WHERE journal_id=NEW.cash_journal_id;
 IF v_base_sum<>NEW.settlement_base_minor THEN
  RAISE EXCEPTION 'Cash journal base amount differs from FX settlement snapshot';
 END IF;
 SELECT ledger_id,status,source_type,source_id INTO v_settlement_journal_ledger,v_settlement_journal_status,
        v_settlement_journal_source_type,v_settlement_journal_source_id
 FROM sana_journal WHERE id=NEW.settlement_journal_id;
 IF v_settlement_journal_ledger IS DISTINCT FROM NEW.ledger_id
    OR v_settlement_journal_status IS DISTINCT FROM 'posted'
    OR v_settlement_journal_source_type IS DISTINCT FROM 'fx_settlement'
    OR v_settlement_journal_source_id IS DISTINCT FROM NEW.id THEN
  RAISE EXCEPTION 'Settlement journal must be posted in the same ledger';
 END IF;
 IF NEW.obligation_currency<>v_ledger_base THEN
  SELECT rate INTO v_rate FROM sana_exchange_rate
   WHERE id=NEW.obligation_exchange_rate_id AND business_instance_id=
     (SELECT business_instance_id FROM sana_ledger WHERE id=NEW.ledger_id)
     AND base_currency=NEW.obligation_currency AND quote_currency=v_ledger_base
     AND status='approved' AND effective_at < (NEW.effective_date+INTERVAL '1 day');
  IF v_rate IS NULL OR v_rate<>NEW.obligation_exchange_rate THEN
   RAISE EXCEPTION 'Obligation rate is not an approved effective rate';
  END IF;
 END IF;
 IF NEW.settlement_currency<>v_ledger_base THEN
  SELECT rate INTO v_rate FROM sana_exchange_rate
   WHERE id=NEW.settlement_exchange_rate_id AND business_instance_id=
     (SELECT business_instance_id FROM sana_ledger WHERE id=NEW.ledger_id)
     AND base_currency=NEW.settlement_currency AND quote_currency=v_ledger_base
     AND status='approved' AND effective_at < (NEW.effective_date+INTERVAL '1 day');
  IF v_rate IS NULL OR v_rate<>NEW.settlement_exchange_rate THEN
   RAISE EXCEPTION 'Settlement rate is not approved and effective';
  END IF;
 ELSE
  IF NEW.settlement_exchange_rate_id IS NOT NULL OR NEW.settlement_exchange_rate<>1 THEN
   RAISE EXCEPTION 'Base-currency settlement must use rate 1 without a rate ID';
  END IF;
 END IF;
 IF NEW.realized_gain_minor+NEW.realized_loss_minor <>
    abs(NEW.settlement_base_minor-NEW.carrying_base_minor) THEN
  RAISE EXCEPTION 'Realized FX gain/loss does not reconcile to base amounts';
 END IF;
 PERFORM set_config('sana.obligation_settlement','on',true);
 PERFORM set_config('sana.fx_settlement','on',true);
 UPDATE sana_obligation
 SET settled_minor=settled_minor+NEW.obligation_amount_minor,
     settled_base_minor=settled_base_minor+NEW.carrying_base_minor,
     open_base_carrying_minor=open_base_carrying_minor-NEW.carrying_base_minor,
     status=CASE WHEN settled_minor+NEW.obligation_amount_minor=amount_minor
       THEN 'settled' ELSE 'partially_settled' END,
     updated_at=now()
 WHERE id=NEW.obligation_id;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_apply_fx_settlement ON sana_fx_settlement;
CREATE TRIGGER trg_sana_apply_fx_settlement
 BEFORE INSERT ON sana_fx_settlement FOR EACH ROW EXECUTE FUNCTION sana_apply_fx_settlement();

CREATE OR REPLACE FUNCTION sana_reject_fx_settlement_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'FX settlement snapshots are append-only'; END;
$$;
DROP TRIGGER IF EXISTS trg_sana_fx_settlement_immutable ON sana_fx_settlement;
CREATE TRIGGER trg_sana_fx_settlement_immutable
 BEFORE UPDATE OR DELETE ON sana_fx_settlement FOR EACH ROW EXECUTE FUNCTION sana_reject_fx_settlement_mutation();

CREATE OR REPLACE FUNCTION sana_protect_obligation_balance()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.ledger_id,NEW.party_id,NEW.direction,NEW.document_type,NEW.document_id,
     NEW.currency,NEW.amount_minor,NEW.base_currency,NEW.amount_base_minor,
     NEW.currency_minor_unit_digits,NEW.base_currency_minor_unit_digits,
     NEW.exchange_rate_id,NEW.exchange_rate,NEW.fx_rounding_mode)
    IS DISTINCT FROM
    (OLD.ledger_id,OLD.party_id,OLD.direction,OLD.document_type,OLD.document_id,
     OLD.currency,OLD.amount_minor,OLD.base_currency,OLD.amount_base_minor,
     OLD.currency_minor_unit_digits,OLD.base_currency_minor_unit_digits,
     OLD.exchange_rate_id,OLD.exchange_rate,OLD.fx_rounding_mode) THEN
  RAISE EXCEPTION 'Obligation identity and original FX snapshot are immutable';
 END IF;
 IF (NEW.settled_minor,NEW.status) IS DISTINCT FROM (OLD.settled_minor,OLD.status)
    AND current_setting('sana.obligation_settlement',true) IS DISTINCT FROM 'on' THEN
  RAISE EXCEPTION 'Obligation settlement changes must use settlement services';
 END IF;
 IF (NEW.settled_base_minor,NEW.open_base_carrying_minor)
    IS DISTINCT FROM (OLD.settled_base_minor,OLD.open_base_carrying_minor)
    AND current_setting('sana.fx_settlement',true) IS DISTINCT FROM 'on' THEN
  RAISE EXCEPTION 'Base carrying balance changes must use FX settlement or revaluation services';
 END IF;
 RETURN NEW;
END;
$$;



CREATE OR REPLACE FUNCTION sana_initialize_obligation_base_snapshot()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_base CHAR(3); v_digits SMALLINT;
BEGIN
 SELECT base_currency INTO v_base FROM sana_ledger WHERE id=NEW.ledger_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'Obligation ledger does not exist'; END IF;
 IF NEW.currency=v_base AND NEW.base_currency IS NULL
    AND NEW.amount_base_minor IS NULL AND NEW.exchange_rate IS NULL THEN
  SELECT minor_unit_digits INTO v_digits FROM sana_currency
   WHERE code=v_base AND is_active=true;
  IF v_digits IS NULL THEN RAISE EXCEPTION 'Ledger base currency is not active'; END IF;
  NEW.base_currency:=v_base;
  NEW.amount_base_minor:=NEW.amount_minor;
  NEW.open_base_carrying_minor:=NEW.amount_minor;
  NEW.currency_minor_unit_digits:=v_digits;
  NEW.base_currency_minor_unit_digits:=v_digits;
  NEW.exchange_rate:=1;
 END IF;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS trg_sana_initialize_obligation_base_snapshot ON sana_obligation;
CREATE TRIGGER trg_sana_initialize_obligation_base_snapshot
 BEFORE INSERT ON sana_obligation
 FOR EACH ROW EXECUTE FUNCTION sana_initialize_obligation_base_snapshot();

CREATE OR REPLACE FUNCTION sana_require_fx_settlement_for_foreign_items()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_obligation_currency CHAR(3); v_base_currency CHAR(3);
BEGIN
 SELECT o.currency,l.base_currency INTO v_obligation_currency,v_base_currency
 FROM sana_obligation o JOIN sana_ledger l ON l.id=o.ledger_id
 WHERE o.id=NEW.obligation_id AND o.ledger_id=NEW.ledger_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'Settlement obligation does not belong to ledger'; END IF;
 IF v_obligation_currency<>v_base_currency THEN
  RAISE EXCEPTION 'Foreign-currency obligations must use the FX settlement service';
 END IF;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS aaa_sana_require_fx_settlement ON sana_settlement_allocation;
CREATE TRIGGER aaa_sana_require_fx_settlement
 BEFORE INSERT ON sana_settlement_allocation
 FOR EACH ROW EXECUTE FUNCTION sana_require_fx_settlement_for_foreign_items();

CREATE OR REPLACE FUNCTION sana_apply_base_currency_settlement_snapshot()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_base CHAR(3); v_open NUMERIC(20,0);
BEGIN
 SELECT l.base_currency,o.open_base_carrying_minor INTO v_base,v_open
 FROM sana_obligation o JOIN sana_ledger l ON l.id=o.ledger_id
 WHERE o.id=NEW.obligation_id AND o.ledger_id=NEW.ledger_id FOR UPDATE OF o;
 IF v_base IS NULL OR v_open IS NULL THEN
  RAISE EXCEPTION 'Base-currency obligation carrying snapshot is missing';
 END IF;
 IF NEW.currency<>v_base OR NEW.allocated_minor>v_open THEN
  RAISE EXCEPTION 'Base-currency settlement exceeds carrying balance';
 END IF;
 PERFORM set_config('sana.fx_settlement','on',true);
 UPDATE sana_obligation
 SET settled_base_minor=settled_base_minor+NEW.allocated_minor,
     open_base_carrying_minor=open_base_carrying_minor-NEW.allocated_minor,
     updated_at=now()
 WHERE id=NEW.obligation_id;
 RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS zzz_sana_base_currency_settlement_snapshot ON sana_settlement_allocation;
CREATE TRIGGER zzz_sana_base_currency_settlement_snapshot
 AFTER INSERT ON sana_settlement_allocation
 FOR EACH ROW EXECUTE FUNCTION sana_apply_base_currency_settlement_snapshot();

COMMIT;
