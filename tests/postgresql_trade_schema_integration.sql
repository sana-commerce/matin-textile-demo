-- PostgreSQL integration checks for the canonical trade domain.
BEGIN;
DO $$
DECLARE
  v_business UUID := gen_random_uuid();
  v_party UUID;
  v_ledger UUID;
  v_product UUID;
  v_warehouse UUID;
  v_invoice UUID;
  v_blocked BOOLEAN := false;
  v_stock NUMERIC(20,3);
BEGIN
  INSERT INTO sana_business_instance
    (id,code,display_name,base_currency,timezone,default_language)
  VALUES (v_business,'ci-trade-'||replace(gen_random_uuid()::text,'-',''),
          'CI Trade Domain','IRR','Asia/Tehran','fa');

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

  INSERT INTO sana_sales_invoice
    (business_instance_id,ledger_id,customer_party_id,invoice_number,status,issue_date,
     currency,subtotal_minor,discount_minor,tax_minor,total_minor)
  VALUES (v_business,v_ledger,v_party,'CI-SALES-001','draft',CURRENT_DATE,
          'IRR',100000,0,0,100000)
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
END;
$$;
ROLLBACK;
