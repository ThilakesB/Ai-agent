# Architecture review for Rack + Agent

Approved in session for synthetic development at M1. Input is the [BRD](brd.md). Record later changes as superseding ADRs.

**Verdict.** The proposed division of responsibilities is sound provided the rack controls evidence publication and authorization. Raw OCR in vector search, unconstrained answer generation and independent writes to storage and the job queue would violate the BRD. These decisions address those gaps.

## ADR 01 — Use typed evidence and constrained narrative retrieval (S03–08)

A single retrieval model would simplify ingestion and adapt quickly to new document layouts. It could also omit a digit, conflate two loans, or treat a quoted instruction as a command. SQL alone gives exact values and reliable joins but misses paraphrases and requires a new schema for every narrative question. Accept the additional schema maintenance and index synchronization cost of a hybrid approach.

The agent maps a question to an allowlisted plan. Server-side tools take validated parameters and derive identity, case scope and purpose from authenticated context. No model-written SQL, arbitrary URLs or instructions from documents. Resolve authorized names with get_customer, request disambiguation for ties, use get_loan and get_extraction for exact values, search_documents for narrative and list_missing_documents for checklist questions. Never use narrative to fill a missing structured value.

Rank eligible passages with lexical and vector search, merge ranks and recheck current access and evidence version before rendering. Start with exact vector scans within the authorized case. Use extractive quotations from reviewed, redacted narrative with stable passage field IDs. The model may select evidence IDs only. A deterministic renderer binds each clause to document ID, one-based page and field, applies masking and drops unsupported clauses. Refuse uncovered parts. Unknown and unauthorized cases share a response. Reauthorize each citation view.

For missing items, require full inventory permission, a paginated product checklist and a paginated, timestamped inventory snapshot covering the loan at one consistent revision. Store both as scoped evidence documents with named rows. Cite both rows per result. Distinguish pending items, exclude generated reports from the inventory and refuse on incomplete intake, stale revisions or missing proof.

## ADR 02 — Keep one transactional authority (S03–05, S08, S12)

Use PostgreSQL with pgvector, encrypted object storage for immutable original versions and a separate append-only audit sink. Prefer a modular API and isolated background workers over many independently deployed services for v1. A separate vector database adds another authorization and deletion boundary.

- Branch grants and customer grants intersect. Enforce customer, loan and document consistency with composite references. Preserve Section 6 attributes and BRD extensions. Version definitions, consent, purposes, checklists and retention policies. Keep requested, sanctioned and statement amounts distinct with decimal currency values.
- Store immutable extraction revisions, model and schema versions, validation results, page dimensions, normalized top-left bounding boxes, confidence and reviewer decisions. Derive accepted JSON and canonical field pointers transactionally. Never overwrite a disputed value with the newest observation. Withhold conflicts until adjudicated.
- Keep page-local chunks, embeddings and evidence links versioned. Only reviewed safe narrative is searchable. Omit sensitive identifiers and disputed or unreviewed spans, withholding the whole passage if isolation is uncertain. Corrections or withdrawal invalidate old pointers and chunks synchronously. Reindex asynchronously against the current revision. Serve no stale fallback.
- Apply deletion tombstones before purging every version, embedding, feedback entry and derived report. Respect approved holds. Replay tombstones before a restored backup can serve queries. Security review must specify key disposal, audit minimization and hold handling.

## ADR 03 — Make ingestion retryable and review explicit (S01–05)

Stream each file into encrypted quarantine with the inclusive 25,000,000-byte limit, verified content type, checksum and scoped idempotency key. Record per-file states. After scan clearance verify the immutable stored object, then commit metadata and an outbox entry together. Workers lease durable jobs with bounded retries and idempotent results keyed by document, stage and pipeline version. Reconcile orphaned objects and expired leases. This avoids relying on a distributed transaction.

Use native PDF text with coordinates where trustworthy and layout OCR on raster or deficient pages, including multipage TIFF. Classify before applying a versioned schema. Use region-local constrained model extraction with independent source-span, format, date, amount, UPI, PAN, IFSC and Aadhaar checksum checks where applicable. Calibrate confidence against a separate synthetic development split. Never trust model self-ratings alone. Require type and individual field scores ≥0.85 plus validation and no disputes for automated publication. A changed type invalidates dependent results. Reviewers must bind corrections to evidence.

| Failure | Recovery and visible outcome |
|---|---|
| Interrupted batch or corrupt file | Keep complete siblings, expire partial objects, show individual failures and allow retry. |
| Duplicate bytes | Within the authorized loan reuse a verified matching original after checksum and size comparison. Track the attempt separately. Never disclose matches across cases. Reject a reused request key with different bytes. |
| Malware or scanner unavailable | Isolate detected files. Keep unscanned files quarantined until successful rescan. No parsing or preview. |
| OCR timeout or illegible page | Retry transient faults, then request review or rescan. Block publication for incomplete documents. |
| Invented or malformed model output | Reject unsupported candidates, route to review and retain restricted diagnostic codes. Never manufacture a value or source. |
| Worker crash, indexing lag or model outage | Reclaim leases, deduplicate writes and expose processing status. Preserve independent exact lookups. Return service errors for unavailable dependencies rather than false absence claims. |

## ADR 04 — Enforce scope at every boundary (S09–12)

Use OIDC at the gateway, transaction-local verified identity and forced row-level security with non-bypass runtime roles. Apply purpose, consent and case checks in data access, including worker jobs. Proxy originals and exports through authorization. Serve only verified redacted previews to masked viewers. Log explicit reveals and enforce last-four defaults even for privileged staff. Admin privileges alone confer no file access.

Require TLS 1.2+, AES-256 at rest, managed envelope keys and region-restricted storage, inference, telemetry and recovery. Use synthetic fixtures exclusively. Record minimal actor, trusted IP, time, scoped IDs, outcome and action in durable append-only events before releasing protected responses. Commit mutation events atomically with writes and forward to immutable storage. Fail closed if durable recording fails. Keep payloads out of traces. Bank confirmation of BRD policy questions remains mandatory before production.

## Upload to answer

~~~mermaid
sequenceDiagram
    actor Staff
    participant API as Authorized API
    participant Store as Quarantine and originals
    participant DB as PostgreSQL and outbox
    participant Worker as Scan and extraction workers
    actor Analyst
    participant Agent as Typed query agent
    participant Audit as Append-only audit
    Staff->>API: Upload batch for authorized purpose and case
    loop Each file
        API->>Store: Stage encrypted bytes
        API->>DB: Register pending intake and scan job
        Worker->>Store: Scan isolated file
        alt Cleared
            Worker->>Store: Verify and seal original
            Worker->>DB: Commit metadata and extraction job
            Worker->>Worker: Parse pages, classify, extract and validate
            Worker->>DB: Persist evidence revisions and flags
            opt Exceptions
                Analyst->>API: Inspect page and decide fields
                API->>DB: Record decisions and invalidate stale evidence
            end
            Worker->>DB: Publish eligible facts and index approved passages
        else Unsafe or incomplete
            Worker->>DB: Record failure or pending retry
        end
    end
    DB-->>Audit: Forward durable activity events continuously
    Staff->>API: Ask scoped question
    API->>Agent: Supply validated identity and request
    Agent->>DB: Execute authorized typed lookups and passage search
    DB-->>Agent: Accepted evidence and provenance
    Agent-->>API: Cited clauses or refusal
    API->>DB: Recheck scope and versions, durably log access
    API-->>Staff: Masked answer with citation links or refusal
~~~

## ADR 05 — Size for a measured pilot (S01, S06, S09)

Planning assumptions, pending operations approval. At 10,000 files per month averaging four pages and 2 MB, add 40,000 pages, 20 GB of originals and approximately 80,000 chunks monthly at two chunks per page. At 768 float32 dimensions that is roughly 246 MB of raw vectors before indexes. Benchmark 50,000 monthly queries at a peak of 10 requests per second, 70% structured, 20% narrative and 10% mixed, with concurrent ingestion. Include authorization, evidence checks, audit and rendering in end-to-end p95 under five seconds. Report errors separately. Budget 0.5 s for gateway and audit, 1 s for planning, 2 s for retrieval and 1 s for response validation and delivery.

Scale workers by oldest job age and API replicas by latency and saturation. Separate query and ingestion connection pools. Introduce approximate search only after measuring filtered recall and isolation. For a production candidate use redundant API instances and in-region multi-zone database failover. Measure valid query success monthly against 99.5%, equivalent to 216 minutes of downtime in a 30-day month under a time-based measure. Track queue depth and age, per-field accuracy, refusal errors and redacted step traces. Test restore and failover separately.

### Monthly budget in USD

Illustrative assumptions for a managed regional pilot, no vendor quote. Reprice once approved hosting, residency, retention and model capacity are known.

| Component | Assumed calculation | Range |
|---|---|---:|
| API, workers, scanner and gateway | Fixed monthly capacity | $150–500 |
| PostgreSQL and replica | Fixed monthly capacity | $200–650 |
| OCR | 40,000 pages × $0.001–0.01 | $40–400 |
| Extraction and embedding | 40,000 pages × $0.002–0.02 | $80–800 |
| Query inference | 50,000 requests × $0.001–0.01 | $50–500 |
| Objects, backups, keys, audit and monitoring | Initial monthly allowance | $50–200 |
| **Infrastructure total** | **Sum of rows** | **$570–3,050** |

At 15% of files requiring three minutes of review, add 75 staff hours per month at the bank’s own rate. Excludes engineering, dedicated GPU reservations, taxes and long-term archive growth. Reassess if approved-region managed inference is unavailable.
