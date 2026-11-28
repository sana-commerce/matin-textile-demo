BEGIN;
CREATE TABLE IF NOT EXISTS sana_currency (
 code CHAR(3) PRIMARY KEY,
 display_name VARCHAR(120) NOT NULL,
 symbol VARCHAR(16),
 minor_unit_digits SMALLINT NOT NULL CHECK (minor_unit_digits BETWEEN 0 AND 4),
 currency_kind VARCHAR(12) NOT NULL CHECK (currency_kind IN ('iso4217','custom')),
 is_active BOOLEAN NOT NULL DEFAULT true,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 CHECK (code = upper(code) AND code ~ '^[A-Z]{3}$'),
 CHECK (length(trim(display_name)) > 0)
);
INSERT INTO sana_currency(code,display_name,symbol,minor_unit_digits,currency_kind) VALUES
 ('IRR','Iranian Rial','﷼',0,'iso4217'),('IRT','Iranian Toman','تومان',0,'custom'),
 ('USD','US Dollar','$',2,'iso4217'),('EUR','Euro','€',2,'iso4217'),
 ('GBP','Pound Sterling','£',2,'iso4217'),('AED','UAE Dirham','د.إ',2,'iso4217'),
 ('TRY','Turkish Lira','₺',2,'iso4217'),('CNY','Chinese Yuan','¥',2,'iso4217'),
 ('JPY','Japanese Yen','¥',0,'iso4217'),('KWD','Kuwaiti Dinar','د.ك',3,'iso4217')
ON CONFLICT (code) DO NOTHING;
CREATE TABLE IF NOT EXISTS sana_business_currency (
 business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
 currency_code CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 is_enabled BOOLEAN NOT NULL DEFAULT true,
 is_base BOOLEAN NOT NULL DEFAULT false,
 display_symbol_override VARCHAR(16),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY (business_instance_id,currency_code)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sana_business_one_base_currency
 ON sana_business_currency(business_instance_id) WHERE is_base;
CREATE INDEX IF NOT EXISTS ix_sana_business_currency_enabled
 ON sana_business_currency(business_instance_id,is_enabled,currency_code);
-- Rate means quote-currency units for one unit of base currency.
CREATE TABLE IF NOT EXISTS sana_exchange_rate (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 business_instance_id UUID NOT NULL REFERENCES sana_business_instance(id) ON DELETE RESTRICT,
 base_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 quote_currency CHAR(3) NOT NULL REFERENCES sana_currency(code) ON DELETE RESTRICT,
 rate NUMERIC(30,12) NOT NULL CHECK (rate > 0),
 effective_at TIMESTAMPTZ NOT NULL,
 source_kind VARCHAR(16) NOT NULL CHECK (source_kind IN ('manual','provider','market','system')),
 source_reference VARCHAR(180),
 status VARCHAR(12) NOT NULL DEFAULT 'draft'
  CHECK (status IN ('draft','approved','rejected','superseded')),
 recorded_by UUID,
 approved_by UUID,
 approved_at TIMESTAMPTZ,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 CHECK (base_currency <> quote_currency OR rate = 1),
 CHECK ((status='approved' AND approved_at IS NOT NULL) OR status <> 'approved')
);
CREATE INDEX IF NOT EXISTS ix_sana_exchange_rate_lookup
 ON sana_exchange_rate(business_instance_id,base_currency,quote_currency,effective_at DESC)
 WHERE status='approved';
CREATE INDEX IF NOT EXISTS ix_sana_exchange_rate_source
 ON sana_exchange_rate(business_instance_id,source_kind,source_reference);
COMMIT;
