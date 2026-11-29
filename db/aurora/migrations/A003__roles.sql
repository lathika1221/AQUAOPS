-- Least-privilege roles (created NOLOGIN; logins are mapped by the environment).
-- aquaops_ops_writer : stream processor (incident upserts only)
-- aquaops_ops_human  : operator tooling (record_incident_action only)
-- aquaops_dms        : AWS DMS source user (read + logical replication; granted rds_replication on Aurora)
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_ops_writer') THEN CREATE ROLE aquaops_ops_writer NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_ops_human') THEN CREATE ROLE aquaops_ops_human NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'aquaops_dms') THEN CREATE ROLE aquaops_dms NOLOGIN; END IF;
END
$$;
GRANT USAGE ON SCHEMA ops TO aquaops_ops_writer, aquaops_ops_human, aquaops_dms;
GRANT SELECT ON ALL TABLES IN SCHEMA ops TO aquaops_ops_writer, aquaops_ops_human, aquaops_dms;
GRANT INSERT, UPDATE ON ops.incidents TO aquaops_ops_writer;
GRANT INSERT ON ops.audit_log TO aquaops_ops_writer, aquaops_ops_human;
GRANT INSERT ON ops.incident_actions TO aquaops_ops_human;
GRANT UPDATE ON ops.incidents TO aquaops_ops_human;
REVOKE EXECUTE ON FUNCTION ops.record_incident_action(text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.record_incident_action(text, text, text, text) TO aquaops_ops_human;
