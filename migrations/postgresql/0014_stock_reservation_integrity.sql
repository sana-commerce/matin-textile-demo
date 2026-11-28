-- Reservation retries must be safe across network retries and concurrent order requests.
BEGIN;

ALTER TABLE sana_stock_reservation
  ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(120);

ALTER TABLE sana_stock_reservation
  ADD CONSTRAINT uq_sana_stock_reservation_business_id UNIQUE (business_instance_id,id);

ALTER TABLE sana_stock_reservation
  ADD COLUMN IF NOT EXISTS status_reason TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sana_stock_reservation_idempotency
  ON sana_stock_reservation(business_instance_id,idempotency_key)
  WHERE idempotency_key IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_sana_stock_reservation_source
  ON sana_stock_reservation(business_instance_id,source_module,source_type,source_id,source_line_id);

-- Reservation lifecycle is auditable even though the current reservation row
-- is updated to support efficient availability queries.
CREATE TABLE IF NOT EXISTS sana_stock_reservation_event (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    business_instance_id UUID NOT NULL,
    reservation_id UUID NOT NULL,
    event_type VARCHAR(16) NOT NULL CHECK
      (event_type IN ('created','released','fulfilled','cancelled')),
    previous_status VARCHAR(16),
    new_status VARCHAR(16) NOT NULL CHECK
      (new_status IN ('active','released','fulfilled','cancelled')),
    reason TEXT,
    actor_user_id UUID REFERENCES sana_user_identity(id) ON DELETE RESTRICT,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (business_instance_id,reservation_id)
      REFERENCES sana_stock_reservation(business_instance_id,id) ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS ix_sana_stock_reservation_event_history
  ON sana_stock_reservation_event(business_instance_id,reservation_id,occurred_at,id);

CREATE OR REPLACE FUNCTION sana_capture_stock_reservation_event()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE event_name VARCHAR(16);
BEGIN
  IF TG_OP='INSERT' THEN
    INSERT INTO sana_stock_reservation_event
      (business_instance_id,reservation_id,event_type,previous_status,new_status,actor_user_id)
    VALUES (NEW.business_instance_id,NEW.id,'created',NULL,NEW.status,
            NULLIF(current_setting('sana.actor_user_id',true),'')::uuid);
    RETURN NEW;
  END IF;

  IF NEW.status IS DISTINCT FROM OLD.status THEN
    event_name := CASE NEW.status
      WHEN 'released' THEN 'released'
      WHEN 'fulfilled' THEN 'fulfilled'
      WHEN 'cancelled' THEN 'cancelled'
      ELSE NULL
    END;
    IF event_name IS NULL OR OLD.status <> 'active' THEN
      RAISE EXCEPTION 'Invalid stock reservation status transition';
    END IF;
    INSERT INTO sana_stock_reservation_event
      (business_instance_id,reservation_id,event_type,previous_status,new_status,reason,actor_user_id)
    VALUES (NEW.business_instance_id,NEW.id,event_name,OLD.status,NEW.status,
            NEW.status_reason,
            NULLIF(current_setting('sana.actor_user_id',true),'')::uuid);
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS sana_stock_reservation_event_capture ON sana_stock_reservation;
CREATE TRIGGER sana_stock_reservation_event_capture
  AFTER INSERT OR UPDATE OF status ON sana_stock_reservation
  FOR EACH ROW EXECUTE FUNCTION sana_capture_stock_reservation_event();

CREATE OR REPLACE FUNCTION sana_reject_stock_reservation_event_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Stock reservation events are append-only';
END;
$$;
DROP TRIGGER IF EXISTS sana_stock_reservation_event_immutable ON sana_stock_reservation_event;
CREATE TRIGGER sana_stock_reservation_event_immutable
  BEFORE UPDATE OR DELETE ON sana_stock_reservation_event
  FOR EACH ROW EXECUTE FUNCTION sana_reject_stock_reservation_event_mutation();

COMMIT;
