-- Synthetic sandbox only. Run as the owner on a dedicated database.
CREATE EXTENSION IF NOT EXISTS vector;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='rack_sandbox_runtime') THEN
        CREATE ROLE rack_sandbox_runtime NOLOGIN NOSUPERUSER NOBYPASSRLS;
    ELSIF EXISTS (SELECT FROM pg_roles WHERE rolname='rack_sandbox_runtime'
                 AND (rolsuper OR rolbypassrls OR rolcanlogin)) THEN
        RAISE EXCEPTION 'unsafe sandbox runtime role';
    END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS sandbox;
REVOKE ALL ON SCHEMA sandbox FROM PUBLIC;
GRANT USAGE ON SCHEMA sandbox TO rack_sandbox_runtime;

CREATE TABLE IF NOT EXISTS sandbox.document (
    document_id text PRIMARY KEY,
    branch text NOT NULL,
    loan_id text NOT NULL CHECK (loan_id ~ '^L[0-9]{3}$'),
    customer_id text NOT NULL CHECK (customer_id='C'||substr(loan_id,2)),
    revision bigint NOT NULL CHECK (revision>0),
    status text NOT NULL CHECK (status IN ('processing','failed','pending','accepted','deleted')),
    payload bytea,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((status='deleted')=(payload IS NULL)),
    CHECK ((branch='014' AND loan_id BETWEEN 'L001' AND 'L120')
        OR (branch='027' AND loan_id BETWEEN 'L121' AND 'L240'))
);
ALTER TABLE sandbox.document ADD COLUMN IF NOT EXISTS created_by text;
ALTER TABLE sandbox.document ALTER COLUMN created_by SET DEFAULT current_setting('rack.actor',true);
CREATE INDEX IF NOT EXISTS sandbox_case ON sandbox.document(branch,loan_id,status);
CREATE TABLE IF NOT EXISTS sandbox.history (
    document_id text REFERENCES sandbox.document,
    revision bigint NOT NULL,
    payload bytea NOT NULL,
    archived_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (document_id, revision)
);

ALTER TABLE sandbox.document ENABLE ROW LEVEL SECURITY;
ALTER TABLE sandbox.document FORCE ROW LEVEL SECURITY;
ALTER TABLE sandbox.history ENABLE ROW LEVEL SECURITY;
ALTER TABLE sandbox.history FORCE ROW LEVEL SECURITY;
REVOKE ALL ON ALL TABLES IN SCHEMA sandbox FROM PUBLIC, rack_sandbox_runtime;
GRANT SELECT, INSERT, UPDATE (revision, status, payload, changed_at)
    ON sandbox.document TO rack_sandbox_runtime;

-- The trigger owner can only append historical versions and purge them on deletion.
DROP POLICY IF EXISTS archive_owner ON sandbox.history;
CREATE POLICY archive_owner ON sandbox.history TO CURRENT_USER USING (true);
CREATE OR REPLACE FUNCTION sandbox.archive() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    IF OLD.status='deleted' OR NEW.revision <> OLD.revision+1 THEN
        RAISE EXCEPTION 'invalid revision';
    END IF;
    IF NEW.status='deleted' THEN
        DELETE FROM sandbox.history WHERE document_id=OLD.document_id;
    ELSE
        INSERT INTO sandbox.history(document_id,revision,payload)
        VALUES (OLD.document_id,OLD.revision,OLD.payload);
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION sandbox.archive() FROM PUBLIC;
DROP TRIGGER IF EXISTS archive ON sandbox.document;
CREATE TRIGGER archive AFTER UPDATE ON sandbox.document
    FOR EACH ROW EXECUTE FUNCTION sandbox.archive();

-- The operator records synthetic purpose grants. Runtime callers cannot write or list them.
CREATE TABLE IF NOT EXISTS sandbox.consent (
    loan_id text PRIMARY KEY CHECK(loan_id ~ '^L[0-9]{3}$'),
    purpose text NOT NULL CHECK(purpose='synthetic_review'),
    notice_version text NOT NULL CHECK(notice_version='synthetic-v1'),
    evidence_ref text NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    withdrawn_at timestamptz
);
REVOKE ALL ON sandbox.consent FROM PUBLIC, rack_sandbox_runtime;
CREATE TABLE IF NOT EXISTS sandbox.hold (
    loan_id text PRIMARY KEY REFERENCES sandbox.consent,
    authority_ref text NOT NULL, reviewer_ref text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    review_on date NOT NULL, released_at timestamptz
);
REVOKE ALL ON sandbox.hold FROM PUBLIC, rack_sandbox_runtime;
CREATE OR REPLACE FUNCTION sandbox.held(l text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
    SELECT EXISTS (SELECT FROM sandbox.hold WHERE loan_id=l AND released_at IS NULL)
$$;
REVOKE ALL ON FUNCTION sandbox.held(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sandbox.held(text) TO rack_sandbox_runtime;
CREATE OR REPLACE FUNCTION sandbox.permitted(l text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER STABLE SET search_path=pg_catalog AS $$
    SELECT NOT sandbox.held(l) AND EXISTS (SELECT FROM sandbox.consent
        WHERE loan_id=l AND purpose='synthetic_review' AND notice_version='synthetic-v1'
          AND withdrawn_at IS NULL)
$$;
REVOKE ALL ON FUNCTION sandbox.permitted(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION sandbox.permitted(text) TO rack_sandbox_runtime;

CREATE OR REPLACE FUNCTION sandbox.in_scope(b text, l text) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('rack.actor',true),'') IS NOT NULL
        AND (current_setting('rack.role',true)='custodian' OR sandbox.permitted(l))
        AND b=current_setting('rack.branch',true)
        AND nullif(current_setting('rack.loans',true),'')::jsonb ? l
$$;
DROP POLICY IF EXISTS read_doc ON sandbox.document;
CREATE POLICY read_doc ON sandbox.document FOR SELECT TO rack_sandbox_runtime
    USING (sandbox.in_scope(branch,loan_id) AND
        (current_setting('rack.role',true)='custodian'
         OR (status<>'deleted' AND current_setting('rack.role',true) IN ('officer','analyst','auditor'))));
DROP POLICY IF EXISTS intake ON sandbox.document;
CREATE POLICY intake ON sandbox.document FOR INSERT TO rack_sandbox_runtime
    WITH CHECK (sandbox.in_scope(branch,loan_id) AND created_by=current_setting('rack.actor',true) AND revision=1 AND status<>'deleted'
        AND current_setting('rack.role',true)='officer');
DROP POLICY IF EXISTS process ON sandbox.document;
CREATE POLICY process ON sandbox.document FOR UPDATE TO rack_sandbox_runtime
    USING (sandbox.in_scope(branch,loan_id) AND current_setting('rack.role',true)='officer'
        AND status='processing')
    WITH CHECK (sandbox.in_scope(branch,loan_id) AND current_setting('rack.role',true)='officer'
        AND status<>'deleted');
DROP POLICY IF EXISTS review ON sandbox.document;
CREATE POLICY review ON sandbox.document FOR UPDATE TO rack_sandbox_runtime
    USING (sandbox.in_scope(branch,loan_id) AND current_setting('rack.role',true)='analyst'
        AND created_by<>current_setting('rack.actor',true) AND status IN ('pending','accepted'))
    WITH CHECK (sandbox.in_scope(branch,loan_id) AND current_setting('rack.role',true)='analyst'
        AND created_by<>current_setting('rack.actor',true) AND status IN ('pending','accepted'));
DROP POLICY IF EXISTS purge ON sandbox.document;
CREATE POLICY purge ON sandbox.document FOR UPDATE TO rack_sandbox_runtime
    USING (sandbox.in_scope(branch,loan_id) AND NOT sandbox.held(loan_id) AND current_setting('rack.role',true)='custodian'
        AND status<>'deleted')
    WITH CHECK (sandbox.in_scope(branch,loan_id) AND NOT sandbox.held(loan_id) AND current_setting('rack.role',true)='custodian'
        AND status='deleted');

-- A successful write and its opaque journal reference have the same commit.
CREATE TABLE IF NOT EXISTS sandbox.commit_receipt (
    event_id uuid PRIMARY KEY,
    branch text NOT NULL,
    document_id text NOT NULL,
    revision bigint NOT NULL,
    committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (document_id,revision)
);
ALTER TABLE sandbox.commit_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE sandbox.commit_receipt FORCE ROW LEVEL SECURITY;
REVOKE ALL ON sandbox.commit_receipt FROM PUBLIC,rack_sandbox_runtime;
GRANT SELECT ON sandbox.commit_receipt TO rack_sandbox_runtime;
DROP POLICY IF EXISTS oversight ON sandbox.commit_receipt;
CREATE POLICY oversight ON sandbox.commit_receipt FOR SELECT TO rack_sandbox_runtime
USING (current_setting('rack.role',true)='auditor' AND branch=current_setting('rack.branch',true));
DROP POLICY IF EXISTS record_write ON sandbox.commit_receipt;
CREATE POLICY record_write ON sandbox.commit_receipt FOR INSERT TO CURRENT_USER WITH CHECK (true);
CREATE OR REPLACE FUNCTION sandbox.record_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
    INSERT INTO sandbox.commit_receipt(event_id,branch,document_id,revision)
        VALUES(COALESCE(NULLIF(current_setting('rack.event',true),'')::uuid,gen_random_uuid()),NEW.branch,NEW.document_id,NEW.revision);
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION sandbox.record_write() FROM PUBLIC;
DROP TRIGGER IF EXISTS record_write ON sandbox.document;
CREATE TRIGGER record_write AFTER INSERT OR UPDATE ON sandbox.document
    FOR EACH ROW EXECUTE FUNCTION sandbox.record_write();
