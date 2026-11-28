-- PostgreSQL integration checks for normalized legacy domain records and immutable snapshots.
BEGIN;
DO $$
DECLARE
 v_business UUID := gen_random_uuid();
 v_batch UUID;
 v_party UUID;
 v_category UUID;
 v_product UUID;
 v_blocked BOOLEAN := false;
BEGIN
 INSERT INTO sana_business_instance
   (id,code,display_name,base_currency,timezone,default_language)
 VALUES (v_business,'ci-domain-'||replace(gen_random_uuid()::text,'-',''),
         'CI Legacy Domain','IRR','Asia/Tehran','fa');
 PERFORM set_config('sana.business_instance_id',v_business::text,true);

 INSERT INTO sana_legacy_import_batch
   (business_instance_id,source_system_code,source_schema_version,source_fingerprint)
 VALUES (v_business,'matin_sqlite','0.5',
         'eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee')
 RETURNING id INTO v_batch;

 INSERT INTO sana_party
   (business_instance_id,party_kind,display_name,primary_phone)
 VALUES (v_business,'organization','CI legacy customer','09120000000')
 RETURNING id INTO v_party;
 INSERT INTO sana_party_role(business_instance_id,party_id,role_code)
 VALUES (v_business,v_party,'customer');
 INSERT INTO sana_customer_profile(business_instance_id,party_id,credit_limit_minor,notes)
 VALUES (v_business,v_party,0,'Original credit limit remains in source snapshot');

 INSERT INTO sana_product_category(business_instance_id,code,name)
 VALUES (v_business,'CI-LEGACY-FABRIC','CI Fabric') RETURNING id INTO v_category;
 INSERT INTO sana_product
   (business_instance_id,category_id,sku,name,base_unit_code,tracking_mode)
 VALUES (v_business,v_category,'CI-FABRIC-01','CI Fabric','m','roll')
 RETURNING id INTO v_product;

 INSERT INTO sana_legacy_source_snapshot
   (business_instance_id,batch_id,source_system,source_entity,source_record_id,
    source_checksum,source_payload)
 VALUES (v_business,v_batch,'matin_sqlite','customers','1',
         'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
         '{"id":1,"name":"CI legacy customer","credit_limit":12345}'::jsonb);
 INSERT INTO sana_legacy_source_snapshot
   (business_instance_id,batch_id,source_system,source_entity,source_record_id,
    source_checksum,source_payload)
 VALUES (v_business,v_batch,'matin_sqlite','customers','1',
         'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff',
         '{"id":1,"name":"CI legacy customer","credit_limit":12345}'::jsonb)
 ON CONFLICT (business_instance_id,source_system,source_entity,source_record_id,source_checksum)
 DO NOTHING;
 IF (SELECT COUNT(*) FROM sana_legacy_source_snapshot
     WHERE business_instance_id=v_business AND source_entity='customers') <> 1 THEN
   RAISE EXCEPTION 'Legacy source snapshot idempotency failed';
 END IF;

 BEGIN
   UPDATE sana_legacy_source_snapshot SET source_payload='{}'::jsonb
    WHERE business_instance_id=v_business;
 EXCEPTION WHEN OTHERS THEN v_blocked := true;
 END;
 IF NOT v_blocked THEN RAISE EXCEPTION 'Legacy source snapshot mutation was not blocked'; END IF;

 IF NOT EXISTS (SELECT 1 FROM sana_party_role
                WHERE business_instance_id=v_business AND party_id=v_party AND role_code='customer') THEN
   RAISE EXCEPTION 'Customer role was not persisted';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM sana_product
                WHERE business_instance_id=v_business AND id=v_product AND base_unit_code='m') THEN
   RAISE EXCEPTION 'Normalized product was not persisted';
 END IF;
END;
$$;
ROLLBACK;
