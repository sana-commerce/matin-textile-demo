-- PostgreSQL integration tests for controlled legacy import batches and canonical mappings.
BEGIN;
DO $$
DECLARE
  v_business UUID := gen_random_uuid();
  v_actor UUID;
  v_batch UUID;
  v_retry_batch UUID;
  v_target UUID := gen_random_uuid();
  v_blocked BOOLEAN := false;
BEGIN
  INSERT INTO sana_business_instance
    (id,code,display_name,base_currency,timezone,default_language)
  VALUES (v_business,'ci-import-'||replace(gen_random_uuid()::text,'-',''),
          'CI Legacy Import','IRR','Asia/Tehran','fa');
  INSERT INTO sana_user_identity(display_name,status)
  VALUES ('CI Import Operator','active') RETURNING id INTO v_actor;
  PERFORM set_config('sana.business_instance_id',v_business::text,true);
  PERFORM set_config('sana.actor_user_id',v_actor::text,true);

  INSERT INTO sana_legacy_import_batch
    (business_instance_id,source_system_code,source_schema_version,source_fingerprint)
  VALUES (v_business,'matin_sqlite','0.5','aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa')
  RETURNING id INTO v_batch;

  IF (SELECT COUNT(*) FROM sana_legacy_import_event
      WHERE business_instance_id=v_business AND batch_id=v_batch AND new_status='draft') <> 1 THEN
    RAISE EXCEPTION 'Initial import batch audit event missing';
  END IF;

  UPDATE sana_legacy_import_batch
     SET status='validated',validation_report='{"rows":7,"warnings":[]}'::jsonb
   WHERE business_instance_id=v_business AND id=v_batch;
  UPDATE sana_legacy_import_batch
     SET status='approved',approved_by=v_actor,approved_at=now()
   WHERE business_instance_id=v_business AND id=v_batch;
  UPDATE sana_legacy_import_batch
     SET status='running',started_at=now()
   WHERE business_instance_id=v_business AND id=v_batch;

  INSERT INTO sana_legacy_record_map
    (business_instance_id,batch_id,source_system,source_entity,source_record_id,
     target_entity,target_record_id,source_checksum,import_status)
  VALUES (v_business,v_batch,'matin_sqlite','customers','17','sana_party',v_target,
          'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb','imported');

  IF (SELECT COUNT(*) FROM sana_legacy_record_map
      WHERE business_instance_id=v_business AND batch_id=v_batch) <> 1 THEN
    RAISE EXCEPTION 'Legacy source-to-target mapping was not stored';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_legacy_import_batch SET status='completed'
     WHERE business_instance_id=v_business AND id=v_batch;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Completion without completed_at was not rejected';
  END IF;

  UPDATE sana_legacy_import_batch SET status='completed',completed_at=now()
   WHERE business_instance_id=v_business AND id=v_batch;

  IF (SELECT COUNT(*) FROM sana_legacy_import_event
      WHERE business_instance_id=v_business AND batch_id=v_batch) <> 5 THEN
    RAISE EXCEPTION 'Legacy import lifecycle audit event count is incorrect';
  END IF;

  v_blocked := false;
  BEGIN
    UPDATE sana_legacy_import_event SET details='{}'::jsonb
     WHERE business_instance_id=v_business AND batch_id=v_batch;
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Legacy import audit mutation was not blocked';
  END IF;

  INSERT INTO sana_legacy_import_batch
    (business_instance_id,source_system_code,source_schema_version,source_fingerprint)
  VALUES (v_business,'matin_sqlite','0.5','dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd')
  RETURNING id INTO v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='validated'
   WHERE business_instance_id=v_business AND id=v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='approved',approved_by=v_actor,approved_at=now()
   WHERE business_instance_id=v_business AND id=v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='running',started_at=now()
   WHERE business_instance_id=v_business AND id=v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='failed',last_error='temporary import failure'
   WHERE business_instance_id=v_business AND id=v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='approved',approved_by=v_actor,approved_at=now()
   WHERE business_instance_id=v_business AND id=v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='running',started_at=now()
   WHERE business_instance_id=v_business AND id=v_retry_batch;
  UPDATE sana_legacy_import_batch SET status='completed',completed_at=now()
   WHERE business_instance_id=v_business AND id=v_retry_batch;

  v_blocked := false;
  BEGIN
    INSERT INTO sana_legacy_record_map
      (business_instance_id,batch_id,source_system,source_entity,source_record_id,
       target_entity,target_record_id,source_checksum,import_status)
    VALUES (v_business,v_batch,'matin_sqlite','customers','17','sana_party',gen_random_uuid(),
            'cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc','imported');
  EXCEPTION WHEN OTHERS THEN
    v_blocked := true;
  END;
  IF NOT v_blocked THEN
    RAISE EXCEPTION 'Duplicate source row mapping was not blocked';
  END IF;
END;
$$;
ROLLBACK;
