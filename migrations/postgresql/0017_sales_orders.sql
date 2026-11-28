BEGIN;
CREATE TABLE IF NOT EXISTS sana_sales_order (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 business_instance_id UUID NOT NULL,
 customer_party_id UUID NOT NULL,
 order_number VARCHAR(100) NOT NULL,
 order_date DATE NOT NULL,
 status VARCHAR(20) NOT NULL CHECK (status IN ('draft','confirmed','in_progress','fulfilled','cancelled','closed')),
 notes TEXT,
 source_created_by VARCHAR(160),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (business_instance_id,id),
 UNIQUE (business_instance_id,order_number),
 FOREIGN KEY (business_instance_id,customer_party_id)
  REFERENCES sana_party(business_instance_id,id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS sana_sales_order_line (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 business_instance_id UUID NOT NULL,
 order_id UUID NOT NULL,
 line_no INTEGER NOT NULL CHECK (line_no > 0),
 product_id UUID NOT NULL,
 source_roll_id VARCHAR(160),
 quantity NUMERIC(20,3) NOT NULL CHECK (quantity > 0),
 unit_code VARCHAR(16) NOT NULL,
 unit_price_minor NUMERIC(20,0),
 discount_minor NUMERIC(20,0),
 line_total_minor NUMERIC(20,0),
 currency_code CHAR(3),
 price_mapping_status VARCHAR(16) NOT NULL DEFAULT 'unmapped'
  CHECK (price_mapping_status IN ('unmapped','mapped')),
 source_amount_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE (business_instance_id,id),
 UNIQUE (business_instance_id,order_id,line_no),
 FOREIGN KEY (business_instance_id,order_id)
  REFERENCES sana_sales_order(business_instance_id,id) ON DELETE RESTRICT,
 FOREIGN KEY (business_instance_id,product_id)
  REFERENCES sana_product(business_instance_id,id) ON DELETE RESTRICT,
 CHECK (jsonb_typeof(source_amount_snapshot)='object'),
 CHECK (
  (price_mapping_status='unmapped' AND unit_price_minor IS NULL AND discount_minor IS NULL
    AND line_total_minor IS NULL AND currency_code IS NULL)
  OR
  (price_mapping_status='mapped' AND unit_price_minor IS NOT NULL AND discount_minor IS NOT NULL
    AND line_total_minor IS NOT NULL AND currency_code IS NOT NULL
    AND unit_price_minor >= 0 AND discount_minor >= 0 AND line_total_minor >= 0)
 )
);
CREATE INDEX IF NOT EXISTS ix_sana_sales_order_customer_date
 ON sana_sales_order(business_instance_id,customer_party_id,order_date DESC);
CREATE INDEX IF NOT EXISTS ix_sana_sales_order_line_product
 ON sana_sales_order_line(business_instance_id,product_id);
COMMIT;
