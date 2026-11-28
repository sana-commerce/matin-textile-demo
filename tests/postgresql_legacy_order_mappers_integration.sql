-- PostgreSQL checks for normalized legacy order headers and lines.
BEGIN;
DO $$
DECLARE
 v_business UUID := gen_random_uuid();
 v_batch UUID;
 v_customer UUID;
 v_product UUID;
 v_order UUID;
 v_line UUID;
BEGIN
 INSERT INTO sana_business_instance
   (id,code,display_name,base_currency,timezone,default_language)
 VALUES (v_business,'ci-orders-'||replace(gen_random_uuid()::text,'-',''),
         'CI Legacy Orders','IRR','Asia/Tehran','fa');
 PERFORM set_config('sana.business_instance_id',v_business::text,true);

 INSERT INTO sana_legacy_import_batch
   (business_instance_id,source_system_code,source_schema_version,source_fingerprint)
 VALUES (v_business,'matin_sqlite','0.5',
         'dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd')
 RETURNING id INTO v_batch;

 INSERT INTO sana_party(business_instance_id,party_kind,display_name)
 VALUES (v_business,'organization','CI Order Customer') RETURNING id INTO v_customer;
 INSERT INTO sana_party_role(business_instance_id,party_id,role_code)
 VALUES (v_business,v_customer,'customer');
 INSERT INTO sana_product(business_instance_id,sku,name,base_unit_code,tracking_mode)
 VALUES (v_business,'CI-ORDER-FABRIC','CI Order Fabric','m','roll')
 RETURNING id INTO v_product;

 INSERT INTO sana_legacy_record_map
  (business_instance_id,batch_id,source_system,source_entity,source_record_id,target_entity,target_record_id,source_checksum)
 VALUES
  (v_business,v_batch,'matin_sqlite','customers','17','sana_party',v_customer,
   'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'),
  (v_business,v_batch,'matin_sqlite','products','29','sana_product',v_product,
   'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb');

 INSERT INTO sana_sales_order
  (business_instance_id,customer_party_id,order_number,order_date,status,notes)
 VALUES (v_business,v_customer,'CI-ORD-001',DATE '2026-11-28','confirmed','CI order')
 RETURNING id INTO v_order;

 INSERT INTO sana_sales_order_line
  (business_instance_id,order_id,line_no,product_id,source_roll_id,quantity,unit_code,
   source_amount_snapshot)
 VALUES (v_business,v_order,1,v_product,'55',72,'m',
         '{"unit_price":620000,"discount":0,"total":44640000}'::jsonb)
 RETURNING id INTO v_line;

 IF NOT EXISTS (SELECT 1 FROM sana_sales_order WHERE id=v_order AND customer_party_id=v_customer) THEN
  RAISE EXCEPTION 'Order customer relation failed';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM sana_sales_order_line
                 WHERE id=v_line AND product_id=v_product AND quantity=72 AND unit_code='m'
                   AND price_mapping_status='unmapped' AND source_roll_id='55') THEN
  RAISE EXCEPTION 'Order line quantity/unit/source price snapshot failed';
 END IF;
 IF (SELECT COUNT(*) FROM sana_sales_order_line WHERE order_id=v_order) <> 1 THEN
  RAISE EXCEPTION 'Order line count mismatch';
 END IF;
END;
$$;
ROLLBACK;
