-- PostgreSQL integration checks for the canonical trade domain.
BEGIN;
DO $$
DECLARE
  v_business UUID := gen_random_uuid();
  v_party UUID;
  v_supplier UUID;
  v_ledger UUID;
  v_product UUID;
  v_warehouse UUID;
  v_invoice UUID;
  v_purchase_invoice UUID;
  v_fx_invoice UUID;
  v_unconfigured_fx_invoice UUID;
  v_wrong_fx_invoice UUID;
  v_fx_rate UUID;
  v_blocked BOOLEAN := false;
  v_stock NUMERIC(20,3);
  v_available NUMERIC(20,3);
BEGIN
  INSERT INTO sana_business_instance
    (id,code,display_name,base_currency,timezone,default_language)
  VALUES (v_business,'ci-trade-'||replace(gen_random_uuid()::text,'-',''),
          'CI Trade Domain','IRR','Asia/Tehran','fa');

  INSERT INTO sana_business_currency(business_instance_id,currency_code,is_enabled,is_base)
  VALUES (v_business,'IRR',true,true),(v_business,'USD',true,false);

  INSERT INTO sana_exchange_rate(
    business_instance_id,base_currency,quote_currency,rate,effective_at,
    source_kind,status,approved_at
  ) VALUES (
    v_business,'USD','IRR',42000,CURRENT_DATE::timestamptz,
    'manual','approved',now()
  ) RETURNING id INTO v_fx_rate;

  INSERT INTO sana_party
    (business_instance_id,party_kind,display_name)
  VALUES (v_business,'organization','CI customer')
  RETURNING id INTO v_party;

  INSERT INTO sana_party_role (business_instance_id,party_id,role_code)
  VALUES (v_business,v_party,'customer');

  INSERT INTO sana_ledger
    (business_instance_id,code,name,base_currency,fiscal_year_label)
  VALUES (v_business,'CI','CI ledger','IRR','1405')
  RETURNING id INTO v_ledger;

  INSERT INTO sana_product
    (business_instance_id,sku,name,base_unit_code,tracking_mode)
  VALUES (v_business,'CI-FABRIC','CI Fabric','m','roll')
  RETURNING id INTO v_product;

  INSERT INTO sana_warehouse
    (business_instance_id,code,name)
  VALUES (v_business,'CI-WH','CI Warehouse')
  RETURNING id INTO v_warehouse;

  INSERT INTO sana_stock_movement
    (business_instance_id,product_id,warehouse_id,movement_type,quantity,unit_code,
     source_module,idempotency_key)
  VALUES (v_business,v_product,v_warehouse,'opening',120.500,'m','inventory','ci-open-'||gen_random_uuid());

  SELECT COALESCE(SUM(CASE WHEN movement_type IN
       ('opening','receipt','transfer_in','adjustment_in','customer_return','production_in')
       THEN quantity ELSE -quantity END),0)
    INTO v_stock
    FROM sana_stock_movement
   WHERE business_instance_id=v_business AND product_id=v_product AND warehouse_id=v_warehouse;
  IF v_stock <> 120.500 THEN
    RAISE EXCEPTION 'Stock movement ledger did not preserve expected quantity';
  END IF;
  SELECT available_quantity INTO v_available FROM sana_available_stock
   WHERE business_instance_id=v_business AND product_id=v_product
     AND warehouse_id=v_warehouse AND unit_code='m';
  IF v_available <> 120.500 THEN
    RAISE EXCEPTION 'Available stock view did not match unreserved physical stock';
  END IF;
  INSERT INTO sana_stock_reservation
    (business_instance_id,product_id,warehouse_id,quantity,unit_code,
     source_module,source_type,source_id,idempotency_key)
  VALUES (v_business,v_product,v_warehouse,25,'m','sales','sales_order',
          gen_random_uuid(),'ci-reserve-'||gen_random_uuid());
  IF (SELECT COUNT(*) FROM sana_stock_reservation_event
       WHERE business_instance_id=v_business AND event_type='created') <> 1 THEN
    RAISE EXCEPTION 'Reservation creation event was not captured';
  END IF;
  UPDATE sana_stock_reservation SET status='released',status_reason='order cancelled',updated_at=now()
   WHERE business_instance_id=v_business AND product_id=v_product;
  IF (SELECT COUNT(*) FROM sana_stock_reservation_event
       WHERE business_instance_id=v_business AND event_type='released') <> 1 THEN
    RAISE EXCEPTION 'Reservation release event was not captured';
  END IF;
  IF (SELECT reason FROM sana_stock_reservation_event
       WHERE business_instance_id=v_business AND event_type='released') <> 'order cancelled' THEN
    RAISE EXCEPTION 'Reservation release reason was not captured';
  END IF;
  v_blocked := false;
  BEGIN
    UPDATE sana_stock_reservation SET status='fulfilled'
     WHERE business_instance_id=v_business AND product_id=v_product;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Terminal reservation status transition was not blocked';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_stock_movement SET reason='illegal overwrite'
     WHERE business_instance_id=v_business AND product_id=v_product;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Stock movement update was not blocked';
  END IF;

  INSERT INTO sana_party
    (business_instance_id,party_kind,display_name)
  VALUES (v_business,'organization','CI supplier')
  RETURNING id INTO v_supplier;
  INSERT INTO sana_party_role (business_instance_id,party_id,role_code)
  VALUES (v_business,v_supplier,'supplier');

  INSERT INTO sana_sales_invoice
    (business_instance_id,ledger_id,customer_party_id,invoice_number,status,issue_date,
     currency,subtotal_minor,discount_minor,tax_minor,total_minor,base_currency,
     currency_minor_unit_digits,base_currency_minor_unit_digits,exchange_rate,
     base_subtotal_minor,base_discount_minor,base_tax_minor,base_total_minor)
  VALUES (v_business,v_ledger,v_party,'CI-SALES-001','draft',CURRENT_DATE,
          'IRR',100000,0,0,100000,'IRR',0,0,1,100000,0,0,100000)
  RETURNING id INTO v_invoice;

  INSERT INTO sana_sales_invoice_line
    (business_instance_id,invoice_id,line_no,product_id,description_snapshot,quantity,
     unit_code,unit_price_minor,discount_minor,line_total_minor)
  VALUES (v_business,v_invoice,1,v_product,'CI Fabric',10,'m',10000,0,100000);

  UPDATE sana_sales_invoice SET status='posted',posted_at=now()
   WHERE business_instance_id=v_business AND id=v_invoice;

  BEGIN
    UPDATE sana_sales_invoice_line SET description_snapshot='illegal mutation'
     WHERE business_instance_id=v_business AND invoice_id=v_invoice AND line_no=1;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Posted sales invoice line mutation was not blocked';
  END IF;

  INSERT INTO sana_purchase_invoice
    (business_instance_id,ledger_id,supplier_party_id,invoice_number,status,issue_date,
     currency,subtotal_minor,discount_minor,tax_minor,total_minor,base_currency,
     currency_minor_unit_digits,base_currency_minor_unit_digits,exchange_rate,
     base_subtotal_minor,base_discount_minor,base_tax_minor,base_total_minor)
  VALUES (v_business,v_ledger,v_supplier,'CI-PURCHASE-001','draft',CURRENT_DATE,
          'IRR',50000,0,0,50000,'IRR',0,0,1,50000,0,0,50000)
  RETURNING id INTO v_purchase_invoice;

  INSERT INTO sana_purchase_invoice_line
    (business_instance_id,invoice_id,line_no,product_id,description_snapshot,quantity,
     unit_code,unit_cost_minor,discount_minor,line_total_minor)
  VALUES (v_business,v_purchase_invoice,1,v_product,'CI Fabric purchase',5,'m',10000,0,50000);

  UPDATE sana_purchase_invoice SET status='posted',posted_at=now()
   WHERE business_instance_id=v_business AND id=v_purchase_invoice;

  v_blocked := false;
  BEGIN
    INSERT INTO sana_purchase_invoice_line
      (business_instance_id,invoice_id,line_no,product_id,description_snapshot,quantity,
       unit_code,unit_cost_minor,discount_minor,line_total_minor)
    VALUES (v_business,v_purchase_invoice,2,v_product,'late line',1,'m',10000,0,10000);
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Adding a line to a posted purchase invoice was not blocked';
  END IF;

  -- A foreign-currency invoice is posted only with a complete approved FX snapshot.
  INSERT INTO sana_sales_invoice
    (business_instance_id,ledger_id,customer_party_id,invoice_number,status,issue_date,
     currency,subtotal_minor,discount_minor,tax_minor,total_minor,base_currency,
     currency_minor_unit_digits,base_currency_minor_unit_digits,exchange_rate_id,
     exchange_rate,fx_rounding_mode,base_subtotal_minor,base_discount_minor,
     base_tax_minor,base_total_minor)
  VALUES (v_business,v_ledger,v_party,'CI-SALES-USD-001','draft',CURRENT_DATE,
          'USD',10000,0,0,10000,'IRR',2,0,v_fx_rate,42000,'ROUND_HALF_UP',
          4200000,0,0,4200000)
  RETURNING id INTO v_fx_invoice;

  UPDATE sana_sales_invoice SET status='posted',posted_at=now()
   WHERE business_instance_id=v_business AND id=v_fx_invoice;

  INSERT INTO sana_sales_invoice
    (business_instance_id,ledger_id,customer_party_id,invoice_number,status,issue_date,
     currency,subtotal_minor,discount_minor,tax_minor,total_minor)
  VALUES (v_business,v_ledger,v_party,'CI-SALES-USD-NO-FX','draft',CURRENT_DATE,
          'USD',10000,0,0,10000)
  RETURNING id INTO v_unconfigured_fx_invoice;

  v_blocked := false;
  BEGIN
    UPDATE sana_sales_invoice SET status='posted',posted_at=now()
     WHERE business_instance_id=v_business AND id=v_unconfigured_fx_invoice;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Foreign-currency invoice posted without an approved FX snapshot';
  END IF;

  INSERT INTO sana_sales_invoice
    (business_instance_id,ledger_id,customer_party_id,invoice_number,status,issue_date,
     currency,subtotal_minor,discount_minor,tax_minor,total_minor,base_currency,
     currency_minor_unit_digits,base_currency_minor_unit_digits,exchange_rate_id,
     exchange_rate,fx_rounding_mode,base_subtotal_minor,base_discount_minor,
     base_tax_minor,base_total_minor)
  VALUES (v_business,v_ledger,v_party,'CI-SALES-USD-WRONG-RATE','draft',CURRENT_DATE,
          'USD',10000,0,0,10000,'IRR',2,0,v_fx_rate,42001,'ROUND_HALF_UP',
          4200100,0,0,4200100)
  RETURNING id INTO v_wrong_fx_invoice;

  v_blocked := false;
  BEGIN
    UPDATE sana_sales_invoice SET status='posted',posted_at=now()
     WHERE business_instance_id=v_business AND id=v_wrong_fx_invoice;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Invoice accepted an FX rate different from the approved rate snapshot';
  END IF;
END;
$$;
ROLLBACK;
