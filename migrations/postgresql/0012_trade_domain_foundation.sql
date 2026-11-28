-- SANA trade domain foundation: party roles, product catalog, sales/purchase invoices and stock ledger.
-- This migration creates the canonical PostgreSQL model. It does NOT copy legacy SQLite rows.
BEGIN;

ALTER TABLE sana_ledger
 ADD CONSTRAINT uq_sana_ledger_business_id UNIQUE (business_instance_id,id);

CREATE TABLE IF NOT EXISTS sana_party_role (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    party_id UUID NOT NULL,
    role_code VARCHAR(32) NOT NULL CHECK (role_code IN
      ('customer','supplier','producer','factory','contractor','agent','carrier','partner')),
    is_active BOOLEAN NOT NULL DEFAULT true,
    valid_from DATE,
    valid_to DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (business_instance_id,party_id)
      REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT,
    UNIQUE (business_instance_id,party_id,role_code),
    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);
CREATE INDEX IF NOT EXISTS ix_sana_party_role_lookup
 ON sana_party_role(business_instance_id,role_code,is_active,party_id);

CREATE TABLE IF NOT EXISTS sana_customer_profile (
    business_instance_id UUID NOT NULL,
    party_id UUID NOT NULL,
    credit_limit_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (credit_limit_minor >= 0),
    price_level_code VARCHAR(40),
    relationship_status VARCHAR(24) NOT NULL DEFAULT 'new',
    assigned_sales_user_id UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    payment_terms_days INTEGER NOT NULL DEFAULT 0 CHECK (payment_terms_days >= 0),
    notes TEXT,
    PRIMARY KEY (business_instance_id,party_id),
    FOREIGN KEY (business_instance_id,party_id)
      REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS sana_supplier_profile (
    business_instance_id UUID NOT NULL,
    party_id UUID NOT NULL,
    default_currency CHAR(3),
    payment_terms_days INTEGER NOT NULL DEFAULT 0 CHECK (payment_terms_days >= 0),
    lead_time_days INTEGER CHECK (lead_time_days IS NULL OR lead_time_days >= 0),
    minimum_order_minor NUMERIC(20,0) CHECK (minimum_order_minor IS NULL OR minimum_order_minor >= 0),
    notes TEXT,
    PRIMARY KEY (business_instance_id,party_id),
    FOREIGN KEY (business_instance_id,party_id)
      REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS sana_product_category (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    parent_id UUID,
    code VARCHAR(60) NOT NULL,
    name VARCHAR(180) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true,
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,code),
    FOREIGN KEY (business_instance_id,parent_id)
      REFERENCES sana_product_category(business_instance_id,id) ON DELETE RESTRICT,
    CHECK (parent_id IS NULL OR parent_id <> id),
    CHECK (length(trim(name)) > 0)
);

CREATE TABLE IF NOT EXISTS sana_product (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    category_id UUID,
    sku VARCHAR(80) NOT NULL,
    name VARCHAR(220) NOT NULL,
    description TEXT,
    base_unit_code VARCHAR(16) NOT NULL,
    tracking_mode VARCHAR(16) NOT NULL DEFAULT 'quantity'
      CHECK (tracking_mode IN ('quantity','lot','serial','roll')),
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,sku),
    FOREIGN KEY (business_instance_id,category_id)
      REFERENCES sana_product_category(business_instance_id,id) ON DELETE RESTRICT,
    CHECK (length(trim(name)) > 0),
    CHECK (length(trim(base_unit_code)) > 0)
);
CREATE INDEX IF NOT EXISTS ix_sana_product_name
 ON sana_product(business_instance_id,name);

CREATE TABLE IF NOT EXISTS sana_product_variant (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    product_id UUID NOT NULL,
    sku VARCHAR(100) NOT NULL,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    color_code VARCHAR(60),
    color_name VARCHAR(100),
    quality_code VARCHAR(60),
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,sku),
    FOREIGN KEY (business_instance_id,product_id)
      REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
    CHECK (jsonb_typeof(attributes)='object')
);
CREATE INDEX IF NOT EXISTS ix_sana_variant_product
 ON sana_product_variant(business_instance_id,product_id,is_active);

CREATE TABLE IF NOT EXISTS sana_product_supplier (
    business_instance_id UUID NOT NULL,
    product_id UUID NOT NULL,
    supplier_party_id UUID NOT NULL,
    supplier_sku VARCHAR(100),
    last_cost_minor NUMERIC(20,0) CHECK (last_cost_minor IS NULL OR last_cost_minor >= 0),
    currency CHAR(3),
    lead_time_days INTEGER CHECK (lead_time_days IS NULL OR lead_time_days >= 0),
    is_preferred BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (business_instance_id,product_id,supplier_party_id),
    FOREIGN KEY (business_instance_id,product_id)
      REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,supplier_party_id)
      REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS sana_warehouse (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    business_unit_id UUID,
    code VARCHAR(60) NOT NULL,
    name VARCHAR(180) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT true,
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,code),
    FOREIGN KEY (business_instance_id,business_unit_id)
      REFERENCES sana_business_unit(business_instance_id,id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS sana_stock_movement (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    product_id UUID NOT NULL,
    variant_id UUID,
    warehouse_id UUID NOT NULL,
    movement_type VARCHAR(24) NOT NULL CHECK (movement_type IN
      ('opening','receipt','issue','transfer_in','transfer_out','adjustment_in','adjustment_out','customer_return','supplier_return','production_in','production_out')),
    quantity NUMERIC(20,3) NOT NULL CHECK (quantity > 0),
    unit_code VARCHAR(16) NOT NULL,
    effective_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    source_module VARCHAR(40) NOT NULL,
    source_type VARCHAR(40),
    source_id UUID,
    source_line_id UUID,
    idempotency_key VARCHAR(120) NOT NULL,
    reason TEXT,
    created_by UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (business_instance_id,product_id)
      REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,variant_id)
      REFERENCES sana_product_variant(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,warehouse_id)
      REFERENCES sana_warehouse(business_instance_id,id) ON DELETE RESTRICT,
    UNIQUE (business_instance_id,idempotency_key)
);
CREATE INDEX IF NOT EXISTS ix_sana_stock_movement_balance
 ON sana_stock_movement(business_instance_id,warehouse_id,product_id,variant_id,effective_at);
CREATE INDEX IF NOT EXISTS ix_sana_stock_movement_source
 ON sana_stock_movement(source_module,source_type,source_id,source_line_id);

CREATE TABLE IF NOT EXISTS sana_stock_reservation (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    product_id UUID NOT NULL,
    variant_id UUID,
    warehouse_id UUID NOT NULL,
    quantity NUMERIC(20,3) NOT NULL CHECK (quantity > 0),
    unit_code VARCHAR(16) NOT NULL,
    source_module VARCHAR(40) NOT NULL,
    source_type VARCHAR(40) NOT NULL,
    source_id UUID NOT NULL,
    source_line_id UUID,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
      CHECK (status IN ('active','released','fulfilled','cancelled')),
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (business_instance_id,product_id)
      REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,variant_id)
      REFERENCES sana_product_variant(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,warehouse_id)
      REFERENCES sana_warehouse(business_instance_id,id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_sana_stock_reservation_active
 ON sana_stock_reservation(business_instance_id,warehouse_id,product_id,variant_id)
 WHERE status='active';

CREATE TABLE IF NOT EXISTS sana_sales_invoice (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    ledger_id UUID NOT NULL,
    customer_party_id UUID NOT NULL,
    invoice_number VARCHAR(100) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft'
      CHECK (status IN ('draft','posted','voided')),
    issue_date DATE NOT NULL,
    due_date DATE,
    currency CHAR(3) NOT NULL,
    subtotal_minor NUMERIC(20,0) NOT NULL CHECK (subtotal_minor >= 0),
    discount_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (discount_minor >= 0),
    tax_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (tax_minor >= 0),
    total_minor NUMERIC(20,0) NOT NULL CHECK (total_minor > 0),
    notes TEXT,
    created_by UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    posted_at TIMESTAMPTZ,
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,invoice_number),
    FOREIGN KEY (business_instance_id,customer_party_id)
      REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,ledger_id)
      REFERENCES sana_ledger(business_instance_id,id) ON DELETE RESTRICT,
    CHECK (due_date IS NULL OR due_date >= issue_date),
    CHECK (subtotal_minor-discount_minor+tax_minor=total_minor)
);
CREATE INDEX IF NOT EXISTS ix_sana_sales_invoice_customer
 ON sana_sales_invoice(business_instance_id,customer_party_id,issue_date DESC);

CREATE TABLE IF NOT EXISTS sana_sales_invoice_line (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    line_no INTEGER NOT NULL CHECK (line_no > 0),
    product_id UUID NOT NULL,
    variant_id UUID,
    description_snapshot TEXT NOT NULL,
    quantity NUMERIC(20,3) NOT NULL CHECK (quantity > 0),
    unit_code VARCHAR(16) NOT NULL,
    unit_price_minor NUMERIC(20,0) NOT NULL CHECK (unit_price_minor >= 0),
    discount_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (discount_minor >= 0),
    line_total_minor NUMERIC(20,0) NOT NULL CHECK (line_total_minor >= 0),
    UNIQUE (business_instance_id,invoice_id,line_no),
    FOREIGN KEY (business_instance_id,invoice_id)
      REFERENCES sana_sales_invoice(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,product_id)
      REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,variant_id)
      REFERENCES sana_product_variant(business_instance_id,id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS sana_purchase_invoice (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    ledger_id UUID NOT NULL,
    supplier_party_id UUID NOT NULL,
    invoice_number VARCHAR(100) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft'
      CHECK (status IN ('draft','posted','voided')),
    issue_date DATE NOT NULL,
    due_date DATE,
    currency CHAR(3) NOT NULL,
    subtotal_minor NUMERIC(20,0) NOT NULL CHECK (subtotal_minor >= 0),
    discount_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (discount_minor >= 0),
    tax_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (tax_minor >= 0),
    total_minor NUMERIC(20,0) NOT NULL CHECK (total_minor > 0),
    notes TEXT,
    created_by UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    posted_at TIMESTAMPTZ,
    UNIQUE (business_instance_id,id),
    UNIQUE (business_instance_id,invoice_number),
    FOREIGN KEY (business_instance_id,supplier_party_id)
      REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,ledger_id)
      REFERENCES sana_ledger(business_instance_id,id) ON DELETE RESTRICT,
    CHECK (due_date IS NULL OR due_date >= issue_date),
    CHECK (subtotal_minor-discount_minor+tax_minor=total_minor)
);
CREATE INDEX IF NOT EXISTS ix_sana_purchase_invoice_supplier
 ON sana_purchase_invoice(business_instance_id,supplier_party_id,issue_date DESC);

CREATE TABLE IF NOT EXISTS sana_purchase_invoice_line (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    invoice_id UUID NOT NULL,
    line_no INTEGER NOT NULL CHECK (line_no > 0),
    product_id UUID NOT NULL,
    variant_id UUID,
    description_snapshot TEXT NOT NULL,
    quantity NUMERIC(20,3) NOT NULL CHECK (quantity > 0),
    unit_code VARCHAR(16) NOT NULL,
    unit_cost_minor NUMERIC(20,0) NOT NULL CHECK (unit_cost_minor >= 0),
    discount_minor NUMERIC(20,0) NOT NULL DEFAULT 0 CHECK (discount_minor >= 0),
    line_total_minor NUMERIC(20,0) NOT NULL CHECK (line_total_minor >= 0),
    UNIQUE (business_instance_id,invoice_id,line_no),
    FOREIGN KEY (business_instance_id,invoice_id)
      REFERENCES sana_purchase_invoice(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,product_id)
      REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
    FOREIGN KEY (business_instance_id,variant_id)
      REFERENCES sana_product_variant(business_instance_id,id) ON DELETE RESTRICT
);

-- Inventory movements are an append-only stock ledger. Corrections use compensating movements.
CREATE OR REPLACE FUNCTION sana_reject_stock_movement_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Stock movements are immutable; record a compensating movement';
END;
$$;
DROP TRIGGER IF EXISTS sana_stock_movement_no_update ON sana_stock_movement;
CREATE TRIGGER sana_stock_movement_no_update BEFORE UPDATE OR DELETE ON sana_stock_movement
 FOR EACH ROW EXECUTE FUNCTION sana_reject_stock_movement_mutation();

CREATE OR REPLACE VIEW sana_stock_balance AS
SELECT business_instance_id,warehouse_id,product_id,variant_id,unit_code,
       SUM(CASE WHEN movement_type IN
         ('opening','receipt','transfer_in','adjustment_in','customer_return','production_in')
         THEN quantity ELSE -quantity END) AS on_hand_quantity
  FROM sana_stock_movement
 GROUP BY business_instance_id,warehouse_id,product_id,variant_id,unit_code;

CREATE OR REPLACE VIEW sana_available_stock AS
SELECT b.business_instance_id,b.warehouse_id,b.product_id,b.variant_id,b.unit_code,
       b.on_hand_quantity-COALESCE(r.reserved_quantity,0) AS available_quantity,
       b.on_hand_quantity,COALESCE(r.reserved_quantity,0) AS reserved_quantity
  FROM sana_stock_balance b
  LEFT JOIN (
    SELECT business_instance_id,warehouse_id,product_id,variant_id,unit_code,
           SUM(quantity) AS reserved_quantity
      FROM sana_stock_reservation WHERE status='active'
     GROUP BY business_instance_id,warehouse_id,product_id,variant_id,unit_code
  ) r ON r.business_instance_id=b.business_instance_id
     AND r.warehouse_id=b.warehouse_id AND r.product_id=b.product_id
     AND r.variant_id IS NOT DISTINCT FROM b.variant_id AND r.unit_code=b.unit_code;

-- A posted invoice is immutable. Corrections are handled by void/reversal documents.
CREATE OR REPLACE FUNCTION sana_reject_posted_invoice_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status='posted' AND NEW IS DISTINCT FROM OLD THEN
    RAISE EXCEPTION 'Posted invoices are immutable; use a reversal/correction workflow';
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_sales_invoice_immutable ON sana_sales_invoice;
CREATE TRIGGER sana_sales_invoice_immutable BEFORE UPDATE ON sana_sales_invoice
 FOR EACH ROW EXECUTE FUNCTION sana_reject_posted_invoice_mutation();
DROP TRIGGER IF EXISTS sana_purchase_invoice_immutable ON sana_purchase_invoice;
CREATE TRIGGER sana_purchase_invoice_immutable BEFORE UPDATE ON sana_purchase_invoice
 FOR EACH ROW EXECUTE FUNCTION sana_reject_posted_invoice_mutation();

CREATE OR REPLACE FUNCTION sana_reject_posted_invoice_line_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  old_status VARCHAR(16);
  new_status VARCHAR(16);
BEGIN
  IF TG_OP <> 'INSERT' THEN
    IF TG_TABLE_NAME='sana_sales_invoice_line' THEN
      SELECT status INTO old_status FROM sana_sales_invoice
       WHERE business_instance_id=OLD.business_instance_id AND id=OLD.invoice_id;
    ELSE
      SELECT status INTO old_status FROM sana_purchase_invoice
       WHERE business_instance_id=OLD.business_instance_id AND id=OLD.invoice_id;
    END IF;
    IF old_status='posted' THEN
      RAISE EXCEPTION 'Lines of a posted invoice are immutable';
    END IF;
  END IF;

  IF TG_OP <> 'DELETE' THEN
    IF TG_TABLE_NAME='sana_sales_invoice_line' THEN
      SELECT status INTO new_status FROM sana_sales_invoice
       WHERE business_instance_id=NEW.business_instance_id AND id=NEW.invoice_id;
    ELSE
      SELECT status INTO new_status FROM sana_purchase_invoice
       WHERE business_instance_id=NEW.business_instance_id AND id=NEW.invoice_id;
    END IF;
    IF new_status='posted' THEN
      RAISE EXCEPTION 'Lines cannot be added to or changed on a posted invoice';
    END IF;
  END IF;

  IF TG_OP='DELETE' THEN RETURN OLD; END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_sales_invoice_line_immutable ON sana_sales_invoice_line;
CREATE TRIGGER sana_sales_invoice_line_immutable BEFORE INSERT OR UPDATE OR DELETE ON sana_sales_invoice_line
 FOR EACH ROW EXECUTE FUNCTION sana_reject_posted_invoice_line_mutation();
DROP TRIGGER IF EXISTS sana_purchase_invoice_line_immutable ON sana_purchase_invoice_line;
CREATE TRIGGER sana_purchase_invoice_line_immutable BEFORE INSERT OR UPDATE OR DELETE ON sana_purchase_invoice_line
 FOR EACH ROW EXECUTE FUNCTION sana_reject_posted_invoice_line_mutation();

-- document_id in sana_obligation remains source-neutral because sales and purchase
-- UUID namespaces are independent. The owning invoice workflow validates source_module,
-- source_id and party/ledger scope in the same transaction.

CREATE OR REPLACE FUNCTION sana_validate_invoice_party_role()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE required_role VARCHAR(16); counterparty_id UUID;
BEGIN
  IF TG_TABLE_NAME='sana_sales_invoice' THEN
    required_role := 'customer';
    counterparty_id := NEW.customer_party_id;
  ELSE
    required_role := 'supplier';
    counterparty_id := NEW.supplier_party_id;
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM sana_party_role r
     WHERE r.business_instance_id=NEW.business_instance_id
       AND r.party_id=counterparty_id
       AND r.role_code=required_role AND r.is_active=true
  ) THEN
    RAISE EXCEPTION 'Invoice counterparty must have an active % role', required_role;
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_sales_invoice_party_role ON sana_sales_invoice;
CREATE TRIGGER sana_sales_invoice_party_role BEFORE INSERT OR UPDATE OF customer_party_id,business_instance_id
 ON sana_sales_invoice FOR EACH ROW EXECUTE FUNCTION sana_validate_invoice_party_role();
DROP TRIGGER IF EXISTS sana_purchase_invoice_party_role ON sana_purchase_invoice;
CREATE TRIGGER sana_purchase_invoice_party_role BEFORE INSERT OR UPDATE OF supplier_party_id,business_instance_id
 ON sana_purchase_invoice FOR EACH ROW EXECUTE FUNCTION sana_validate_invoice_party_role();

CREATE OR REPLACE FUNCTION sana_validate_product_supplier_role()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM sana_party_role r
     WHERE r.business_instance_id=NEW.business_instance_id
       AND r.party_id=NEW.supplier_party_id
       AND r.role_code='supplier' AND r.is_active=true
  ) THEN
    RAISE EXCEPTION 'Product supplier must have an active supplier role';
  END IF;
  RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS sana_product_supplier_role_guard ON sana_product_supplier;
CREATE TRIGGER sana_product_supplier_role_guard BEFORE INSERT OR UPDATE
 ON sana_product_supplier FOR EACH ROW EXECUTE FUNCTION sana_validate_product_supplier_role();

-- Idempotent cross-reference for controlled imports from legacy systems.
-- Source identifiers are text because legacy SQLite keys may be integers or strings.
CREATE TABLE IF NOT EXISTS sana_legacy_record_map (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
    source_system VARCHAR(80) NOT NULL,
    source_entity VARCHAR(80) NOT NULL,
    source_record_id VARCHAR(160) NOT NULL,
    target_entity VARCHAR(80) NOT NULL,
    target_record_id UUID NOT NULL,
    source_checksum CHAR(64),
    import_status VARCHAR(16) NOT NULL DEFAULT 'imported'
      CHECK (import_status IN ('staged','imported','verified','rejected')),
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    verified_at TIMESTAMPTZ,
    notes TEXT,
    UNIQUE (business_instance_id,source_system,source_entity,source_record_id),
    UNIQUE (business_instance_id,target_entity,target_record_id),
    CHECK (length(trim(source_system))>0 AND length(trim(source_entity))>0
       AND length(trim(source_record_id))>0 AND length(trim(target_entity))>0)
);
CREATE INDEX IF NOT EXISTS ix_sana_legacy_map_status
 ON sana_legacy_record_map(business_instance_id,import_status,source_entity);

COMMIT;
