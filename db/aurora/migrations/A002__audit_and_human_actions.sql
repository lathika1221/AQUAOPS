-- Audit trigger on every operational table, updated_at maintenance, and the only path by
-- which an incident can become acknowledged or closed: ops.record_incident_action (a person).

CREATE FUNCTION ops.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

-- trigger arguments name the primary-key columns of the audited table
CREATE FUNCTION ops.audit() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    r  jsonb;
    pk text;
BEGIN
    r := CASE WHEN TG_OP = 'DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    SELECT string_agg(r ->> col, '|') INTO pk FROM unnest(TG_ARGV) AS col;
    INSERT INTO ops.audit_log (actor, entity, entity_id, action, old_row, new_row)
    VALUES (COALESCE(NULLIF(current_setting('aquaops.actor', true), ''), session_user), TG_TABLE_NAME, pk, TG_OP,
            CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END, CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END);
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

-- acknowledged / closed can only be set inside record_incident_action (which sets the flag)
CREATE FUNCTION ops.guard_incident_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IN ('acknowledged', 'closed') AND NEW.status IS DISTINCT FROM OLD.status
       AND COALESCE(current_setting('aquaops.human_action', true), '') <> 'on' THEN
        RAISE EXCEPTION 'incident % can only be % by a person (ops.record_incident_action)', NEW.incident_id, NEW.status;
    END IF;
    -- the stream processor's login can never set a human status, even by setting the flag itself
    IF NEW.status IN ('acknowledged', 'closed') AND NEW.status IS DISTINCT FROM OLD.status
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_ops_writer')
       AND pg_has_role(session_user, 'aquaops_ops_writer', 'MEMBER')
       AND NOT pg_has_role(session_user, 'aquaops_ops_human', 'MEMBER') THEN
        RAISE EXCEPTION 'the stream processor role cannot change incident % to %', NEW.incident_id, NEW.status;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER incidents_touch BEFORE UPDATE ON ops.incidents FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();
CREATE TRIGGER facilities_touch BEFORE UPDATE ON ops.facilities FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();
CREATE TRIGGER cooling_touch BEFORE UPDATE ON ops.cooling_systems FOR EACH ROW EXECUTE FUNCTION ops.touch_updated_at();
CREATE TRIGGER incidents_guard BEFORE UPDATE ON ops.incidents FOR EACH ROW EXECUTE FUNCTION ops.guard_incident_status();
CREATE TRIGGER incidents_audit AFTER INSERT OR UPDATE OR DELETE ON ops.incidents FOR EACH ROW EXECUTE FUNCTION ops.audit('incident_id');
CREATE TRIGGER actions_audit AFTER INSERT OR UPDATE OR DELETE ON ops.incident_actions FOR EACH ROW EXECUTE FUNCTION ops.audit('action_id');
CREATE TRIGGER facilities_audit AFTER INSERT OR UPDATE OR DELETE ON ops.facilities FOR EACH ROW EXECUTE FUNCTION ops.audit('facility_id');
CREATE TRIGGER cooling_audit AFTER INSERT OR UPDATE OR DELETE ON ops.cooling_systems FOR EACH ROW EXECUTE FUNCTION ops.audit('facility_id', 'cooling_mode');
CREATE TRIGGER locations_audit AFTER INSERT OR UPDATE OR DELETE ON ops.locations FOR EACH ROW EXECUTE FUNCTION ops.audit('site');

CREATE FUNCTION ops.record_incident_action(p_incident text, p_action text, p_actor text, p_note text DEFAULT NULL)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    aid text;
BEGIN
    INSERT INTO ops.incident_actions (incident_id, action, actor, note) VALUES (p_incident, p_action, p_actor, p_note)
    RETURNING action_id INTO aid;
    PERFORM set_config('aquaops.actor', p_actor, true);
    PERFORM set_config('aquaops.human_action', 'on', true);
    IF p_action = 'acknowledge' THEN
        UPDATE ops.incidents SET status = 'acknowledged', acknowledged_by = p_actor, acknowledged_at = now()
         WHERE incident_id = p_incident AND status IN ('open', 'cleared_pending_review');
    ELSIF p_action = 'close' THEN
        UPDATE ops.incidents SET status = 'closed' WHERE incident_id = p_incident;
    ELSIF p_action = 'reopen' THEN
        UPDATE ops.incidents SET status = 'open' WHERE incident_id = p_incident;
    END IF;
    PERFORM set_config('aquaops.human_action', 'off', true);
    RETURN aid;
END;
$$;

-- Heartbeat for CDC lag measurement (called every minute by the scheduler during CDC tests)
CREATE FUNCTION ops.cdc_beat() RETURNS bigint LANGUAGE sql AS $$
    UPDATE ops.cdc_heartbeat SET beat_seq = beat_seq + 1, beat_at = clock_timestamp() WHERE heartbeat_id = 1 RETURNING beat_seq;
$$;
