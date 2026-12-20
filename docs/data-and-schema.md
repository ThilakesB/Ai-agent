# Data and schema proposal

M1 approval granted in session for the schema and generator specification. Inputs are the [BRD](brd.md), [architecture](architecture-review.md) and [security review](security-and-compliance.md). Synthetic development only.

## ADR 10 — Keep evidence revisions and publish by reference

A mutable field alone loses the original reading after correction. Keep one extraction per occurrence and revision, with a new row for each decision. A publication links a particular accepted reading to the current document revision. Canonical customer and loan columns are rebuildable projections. Require a matching current pointer for any factual answer. Opaque IDs come from the service. Money is INR in rupees, rates are percentage points and leading zeros survive in text identifiers. Use normalized top-left boxes in left, top, right, bottom order.

## ADR 11 — Start with a closed database

Apply this one-time baseline as a migration owner in a fresh PostgreSQL database with pgvector available. Use forced row security with no runtime grants until the access migration below. A loan determines the customer and branch through foreign keys. The duplicate customer key on a document prevents mismatched intake. A separate protected deletion ledger and audit stream retain opaque references after a source is purged. Index lexical search and case scope first, then calculate vector distance over scoped current passages per ADR 05.

```sql
BEGIN;
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA rack;
REVOKE ALL ON SCHEMA rack FROM PUBLIC;
SET LOCAL search_path = rack, public;
CREATE DOMAIN score AS numeric CHECK (VALUE BETWEEN 0 AND 1);
CREATE TABLE principal (
  actor_id uuid PRIMARY KEY, issuer text NOT NULL, subject text NOT NULL,
  enabled boolean NOT NULL DEFAULT false, UNIQUE (issuer,subject)
);
CREATE TABLE customer (
  customer_id uuid PRIMARY KEY, branch_id text NOT NULL, full_name text,
  address text, phone text, email text, upi_id text,
  pan_masked text CHECK (pan_masked ~ '^[*]{4}[A-Z0-9]{4}$'),
  aadhaar_masked text CHECK (aadhaar_masked ~ '^[*]{4}[0-9]{4}$')
);
CREATE INDEX customer_lookup ON customer(branch_id,lower(full_name));
CREATE TABLE loan (
  loan_id uuid PRIMARY KEY, customer_id uuid NOT NULL REFERENCES customer,
  product_type text, requested_amount numeric(18,2), sanctioned_amount numeric(18,2),
  interest_rate numeric(9,5), tenure_months integer CHECK (tenure_months>0),
  sanction_date date, status text, account_number text, ifsc text,
  inventory_rev bigint NOT NULL DEFAULT 1, UNIQUE (loan_id,customer_id)
);
CREATE INDEX loan_customer ON loan(customer_id);
CREATE TABLE authorization_grant (
  grant_id uuid PRIMARY KEY, actor_id uuid NOT NULL REFERENCES principal,
  role_name text NOT NULL, action text NOT NULL, purpose text NOT NULL,
  branch_id text, customer_id uuid REFERENCES customer, loan_id uuid,
  approved_by uuid NOT NULL REFERENCES principal CHECK (approved_by<>actor_id),
  expires_at timestamptz NOT NULL, revoked_at timestamptz,
  CHECK (loan_id IS NULL OR customer_id IS NOT NULL),
  FOREIGN KEY (loan_id,customer_id) REFERENCES loan(loan_id,customer_id)
);
CREATE INDEX grant_lookup ON authorization_grant(actor_id,purpose,action,loan_id)
  WHERE revoked_at IS NULL;
CREATE TABLE consent (
  consent_id uuid PRIMARY KEY, loan_id uuid NOT NULL REFERENCES loan,
  purpose text NOT NULL, notice_version text NOT NULL, evidence_ref uuid NOT NULL,
  captured_at timestamptz NOT NULL, withdrawn_at timestamptz,
  status text NOT NULL CHECK (status IN ('active','withdrawn','expired'))
);
CREATE INDEX consent_lookup ON consent(loan_id,purpose,captured_at DESC);
CREATE TABLE policy_version (
  policy_id uuid PRIMARY KEY, kind text NOT NULL, name text NOT NULL,
  version integer NOT NULL, definition jsonb NOT NULL, UNIQUE(kind,name,version)
);
CREATE TABLE document (
  document_id uuid PRIMARY KEY, customer_id uuid NOT NULL, loan_id uuid NOT NULL,
  uploaded_by uuid NOT NULL REFERENCES principal, uploaded_at timestamptz NOT NULL,
  object_version uuid NOT NULL UNIQUE, wrapped_key_ref uuid NOT NULL,
  checksum bytea NOT NULL CHECK (octet_length(checksum)=32),
  byte_count integer NOT NULL CHECK (byte_count BETWEEN 1 AND 25000000),
  page_count integer CHECK (page_count>0), doc_type text, type_score score,
  state text NOT NULL CHECK (state IN ('quarantine','processing','review','accepted','failed','blocked')),
  revision bigint NOT NULL DEFAULT 1, schema_id uuid REFERENCES policy_version,
  retention_id uuid NOT NULL REFERENCES policy_version, retention_until timestamptz NOT NULL,
  report_for_rev bigint, checklist_id uuid REFERENCES policy_version,
  accepted_json jsonb NOT NULL DEFAULT '{}',
  FOREIGN KEY (loan_id,customer_id) REFERENCES loan(loan_id,customer_id),
  UNIQUE (loan_id,document_id),
  CHECK (state <> 'accepted' OR (page_count IS NOT NULL AND doc_type IS NOT NULL))
);
CREATE INDEX doc_case ON document(loan_id,state,doc_type);
CREATE INDEX doc_expiry ON document(retention_until);
CREATE UNIQUE INDEX doc_dedup ON document(loan_id,checksum,byte_count)
  WHERE state IN ('processing','review','accepted') AND report_for_rev IS NULL;
CREATE TABLE intake (
  loan_id uuid NOT NULL REFERENCES loan, actor_id uuid NOT NULL REFERENCES principal,
  request_id uuid NOT NULL, batch_id uuid NOT NULL, checksum bytea,
  document_id uuid, state text NOT NULL, started_at timestamptz NOT NULL,
  PRIMARY KEY(loan_id,actor_id,request_id),
  FOREIGN KEY (loan_id,document_id) REFERENCES document(loan_id,document_id)
);
CREATE TABLE job (
  document_id uuid REFERENCES document, stage text, pipeline_version text, revision bigint,
  attempts integer NOT NULL DEFAULT 0, ready_at timestamptz NOT NULL,
  lease_until timestamptz, finished_at timestamptz,
  PRIMARY KEY(document_id,stage,pipeline_version,revision)
);
CREATE INDEX job_ready ON job(ready_at) WHERE finished_at IS NULL;
CREATE TABLE source_page (
  document_id uuid REFERENCES document, page integer CHECK (page>=1),
  width integer NOT NULL CHECK(width>0), height integer NOT NULL CHECK(height>0),
  text_ref uuid, PRIMARY KEY(document_id,page)
);
CREATE TABLE extraction (
  extraction_id uuid PRIMARY KEY, document_id uuid NOT NULL, revision bigint NOT NULL,
  field_name text NOT NULL, occurrence integer NOT NULL DEFAULT 1 CHECK(occurrence>0),
  value jsonb NOT NULL, confidence score NOT NULL, page integer NOT NULL,
  bbox numeric[] NOT NULL, model_version text NOT NULL, schema_id uuid NOT NULL REFERENCES policy_version,
  validation jsonb NOT NULL, decision text NOT NULL
    CHECK (decision IN ('pending','auto','approved','corrected','rejected','disputed')),
  reviewed_by uuid REFERENCES principal, reviewed_at timestamptz,
  previous_id uuid, FOREIGN KEY (document_id,page) REFERENCES source_page,
  UNIQUE(document_id,field_name,occurrence,extraction_id),
  FOREIGN KEY(document_id,field_name,occurrence,previous_id)
    REFERENCES extraction(document_id,field_name,occurrence,extraction_id),
  CHECK (array_dims(bbox)='[1:4]' AND cardinality(bbox)=4 AND array_position(bbox,NULL) IS NULL
    AND bbox[1]>=0 AND bbox[2]>=0 AND bbox[1]<bbox[3] AND bbox[2]<bbox[4]
    AND bbox[3]<=1 AND bbox[4]<=1),
  CHECK (decision<>'auto' OR confidence>=0.85),
  CHECK ((reviewed_by IS NULL)=(reviewed_at IS NULL)),
  CHECK (decision NOT IN ('approved','corrected','rejected') OR reviewed_by IS NOT NULL),
  UNIQUE(document_id,field_name,occurrence,extraction_id,decision)
);
CREATE INDEX review_queue ON extraction(document_id,revision) WHERE decision IN ('pending','disputed');
CREATE TABLE publication (
  document_id uuid, field_name text, occurrence integer, extraction_id uuid NOT NULL,
  decision text NOT NULL CHECK (decision IN ('auto','approved','corrected')),
  revision bigint NOT NULL, canonical boolean NOT NULL DEFAULT false,
  PRIMARY KEY(document_id,field_name,occurrence),
  FOREIGN KEY(document_id,field_name,occurrence,extraction_id,decision)
    REFERENCES extraction(document_id,field_name,occurrence,extraction_id,decision)
);
CREATE TABLE passage (
  document_id uuid, revision bigint, field_name text, page integer NOT NULL,
  safe_text text NOT NULL, embedding vector(768) NOT NULL, model_version text NOT NULL,
  reviewed_by uuid NOT NULL REFERENCES principal, reviewed_at timestamptz NOT NULL,
  PRIMARY KEY(document_id,revision,field_name),
  FOREIGN KEY(document_id,page) REFERENCES source_page
);
CREATE INDEX passage_search ON passage USING gin(to_tsvector('simple',safe_text));
CREATE TABLE tombstone (
  document_id uuid PRIMARY KEY, blocked_at timestamptz NOT NULL, reason_code text NOT NULL
);
CREATE TABLE legal_hold (
  hold_id uuid PRIMARY KEY, document_id uuid NOT NULL, authority_ref uuid NOT NULL,
  reviewer uuid NOT NULL REFERENCES principal, review_due date NOT NULL, released_at timestamptz
);
CREATE TABLE purge_receipt (
  document_id uuid REFERENCES tombstone, store text, completed_at timestamptz NOT NULL,
  receipt_ref uuid NOT NULL, PRIMARY KEY(document_id,store)
);
CREATE TABLE audit_event (
  event_id uuid PRIMARY KEY, occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  actor_id uuid NOT NULL, initiated_by uuid, source_ip inet NOT NULL,
  scope_id uuid, revision bigint, purpose text NOT NULL, action text NOT NULL,
  outcome text NOT NULL, reason_code text NOT NULL, trace_id uuid NOT NULL
);
CREATE INDEX audit_scope ON audit_event(scope_id,occurred_at);
DO $secure$
DECLARE t text;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname='rack' LOOP
    EXECUTE format('ALTER TABLE rack.%I ENABLE ROW LEVEL SECURITY',t);
    EXECUTE format('ALTER TABLE rack.%I FORCE ROW LEVEL SECURITY',t);
  END LOOP;
END $secure$;
COMMIT;
```

### Migration and verification plan

1. **V001** applies the baseline once under a migration lock. Pin and record engine and extension versions, migration checksum and deployment time. Confirm every table forces row security and default access fails. Provision encrypted storage independently.
2. **V002** adds non-owner, non-bypass roles, narrow procedures and action-specific policies before API access. Bind validated transaction identity to active grants, matching branch, customer, loan, purpose and latest active consent. Null scope confers no case rights. Deny self-review. Only a separate service may append audit events. No runtime changes to history. Test both same-name branches, revocation, stale jobs, withdrawal, admin isolation and rollback logging.
3. **V003** installs transactional publication, invalidation and purge procedures. Lock the case, verify source page range, classification, version, validator outcomes and latest review. Represent type review as a reserved doc_type extraction. Remove superseded pointers, enforce a single canonical reading per subject and field, rebuild projections and JSON, invalidate passages and increment inventory revision in the same transaction as the audit event. Verify conflicts, concurrent edits, duplicates, denied reveals and restore after deletion. Restrict cross-loan customer projections to evidence authorized in the active case.
4. Deploy later changes additively. Backfill in bounded batches, verify counts, citations and permissions, switch readers, then retire old columns after rollback testing. Roll back uncommitted migrations transactionally. For incompatible changes restore a verified encrypted snapshot in isolation, replay the deletion ledger and reconcile object versions and audit IDs before reconnecting.

## ADR 12 — Freeze synthetic evidence before evaluation

A customer split prevents related documents leaking into calibration. Generate versioned fixtures from seed 61401, fixed UTC epoch 2026-01-01, pinned fonts, renderer and deterministic per-customer random streams. Use invented names, fictional addresses, reserved example email domains, simulated payment handles and non-routable test identifiers. No external lookups, deliveries, real records or model-generated truth. Mark every page synthetic.

- Create 240 customers with one loan each, evenly split across branches 014 and 027. In each branch assign 60 to development, 20 to confidence calibration and 40 to held-out evaluation. Include same-name pairs within and across branches. Assign separate intake, review, audit and admin actors. Include revoked grants and withdrawn consent in separate authorization scenarios.
- Render 240 KYC records, 240 applications, 120 statements, 60 sanction letters and 60 other documents. In each consecutive block of four cases within each split and branch, give the first two statements, the third a sanction letter and the fourth an unrelated attachment. Total 720 originals. Rotate native PDF, scan PDF, PNG, JPG and TIFF by document ordinal modulo five. Include multipage TIFF and PDF. Use a synthetic checklist requiring KYC, application and statement, with versioned pending and absent cases.
- Rotate skew, blur, compression and faint print independently of file format. In each split mark every tenth application with a missing UPI, every eleventh with an invalid IFSC, every thirteenth with a conflicting account and every seventeenth KYC with an invalid checksum. Include instructions embedded in visible and hidden PDF text. Keep pristine, distorted and missing-value labels distinct. Add separate retry, corrupted, boundary-size and scanner-outage fixtures outside the 720. Inject score boundaries 0.8499 and 0.85 in gating tests only.
- Emit a manifest of IDs, split, template version, checksum and perturbations. Keep evaluator-only JSONL truth outside the rack with printed values, expected validation and publication decisions, page, box, field occurrence, expected claims or refusal and permitted citations. Check counts, split disjointness, checksums and nonempty support per target. Preserve leading zeros and identifier case, normalize Unicode NFC and whitespace for prose, use ISO dates and exact decimal INR. Score pre-review transcription against printed truth including malformed readings, and separately score refusal of invalid values. Report BRD thresholds by field, support, missing-value errors, false positives, review rate and post-review scores. Never tune on held-out results.

### Baseline validation record

The lead ran the V001 block in an isolated PGlite instance reporting PostgreSQL 19.0 with pgvector. The rack schema contained 17 tables with forced row security and 35 indexes including constraint indexes. An unprivileged role received SQLSTATE 42501 on the schema. After granting schema usage and customer SELECT, the role still saw zero rows from a table seeded with one synthetic customer. Orthogonal vectors returned cosine distance 1. This verifies baseline default denial only. Repeat on the target PostgreSQL deployment and test V002 and V003 separately.
