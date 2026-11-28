DO $$
DECLARE v_business UUID := gen_random_uuid(); v_rejected BOOLEAN; v_rate UUID; v_journal_rate_scale INTEGER;
BEGIN
 IF NOT EXISTS (SELECT 1 FROM sana_currency WHERE code='IRR' AND minor_unit_digits=0 AND currency_kind='iso4217') THEN
  RAISE EXCEPTION 'IRR currency metadata is missing';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM sana_currency WHERE code='IRT' AND minor_unit_digits=0 AND currency_kind='custom') THEN
  RAISE EXCEPTION 'IRT must be explicitly marked as a custom business currency';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM sana_currency WHERE code='KWD' AND minor_unit_digits=3) THEN
  RAISE EXCEPTION 'Three-decimal currency precision was not preserved';
 END IF;
 SELECT numeric_scale INTO v_journal_rate_scale
  FROM information_schema.columns
  WHERE table_schema='public' AND table_name='sana_journal_line'
    AND column_name='exchange_rate';
 IF v_journal_rate_scale <> 12 THEN
  RAISE EXCEPTION 'Journal exchange rate precision must be 12 decimal places';
 END IF;
 INSERT INTO sana_business_instance(id,code,display_name,base_currency)
 VALUES (v_business,'CURR-IT','Currency Integration Test','IRR');
 INSERT INTO sana_business_currency(business_instance_id,currency_code,is_enabled,is_base)
 VALUES (v_business,'IRR',true,true),(v_business,'IRT',true,false),(v_business,'USD',true,false);
 v_rejected := false;
 BEGIN
  INSERT INTO sana_business_currency(business_instance_id,currency_code,is_enabled,is_base)
  VALUES (v_business,'IRR',true,true);
 EXCEPTION WHEN unique_violation THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'Multiple base currencies were accepted'; END IF;
 INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,effective_at,source_kind,status,approved_at)
 VALUES (v_business,'USD','IRR',42000,'2026-11-28T10:00:00Z','manual','approved',now())
 RETURNING id INTO v_rate;
 v_rejected := false;
 BEGIN
  INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,effective_at,source_kind)
  VALUES (v_business,'USD','EUR',0,'2026-11-28T10:00:00Z','manual');
 EXCEPTION WHEN OTHERS THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'Non-positive exchange rate was accepted'; END IF;
 v_rejected := false;
 BEGIN
  INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,effective_at,source_kind)
  VALUES (v_business,'USD','USD',1.5,'2026-11-28T10:00:00Z','manual');
 EXCEPTION WHEN check_violation THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'Non-unit self-conversion rate was accepted'; END IF;
 v_rejected := false;
 BEGIN
  INSERT INTO sana_exchange_rate(business_instance_id,base_currency,quote_currency,rate,effective_at,source_kind)
  VALUES (v_business,'USD','EUR',1.1,'2026-11-28T10:00:00Z','manual');
 EXCEPTION WHEN OTHERS THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'FX quote using a disabled business currency was accepted'; END IF;
 v_rejected := false;
 BEGIN
  INSERT INTO sana_business_currency(business_instance_id,currency_code,is_enabled,is_base)
  VALUES (v_business,'EUR',true,true);
 EXCEPTION WHEN OTHERS THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'A currency other than the configured business base was marked as base'; END IF;
 v_rejected := false;
 BEGIN
  UPDATE sana_exchange_rate SET rate=43000 WHERE id=v_rate;
 EXCEPTION WHEN OTHERS THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'An approved exchange rate was mutable'; END IF;
 v_rejected := false;
 BEGIN
  UPDATE sana_currency SET minor_unit_digits=3 WHERE code='USD';
 EXCEPTION WHEN OTHERS THEN v_rejected := true;
 END;
 IF NOT v_rejected THEN RAISE EXCEPTION 'Currency precision metadata was mutable'; END IF;
 RAISE NOTICE 'SANA currency foundation integration tests passed';
END;
$$;
