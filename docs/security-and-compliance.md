# Security and compliance review

Approved in session for synthetic development only. Based on the [BRD](brd.md) and [architecture ADRs 01–05](architecture-review.md). No control has been tested. No bank policy or legal approval is implied.

## STRIDE threat model

Trust boundaries run from the staff browser through OIDC and the API to scoped data stores, from untrusted files through quarantine to isolated workers and models, and from service identities to independent key, audit and backup systems.

| Threat | Example | Required control and negative test |
|---|---|---|
| Spoofing | Replayed login or forged IP | Verify issuer, audience, signature, expiry, state and nonce. Use PKCE and secure HttpOnly SameSite sessions with CSRF protection. Ignore untrusted forwarding headers. Reject expired sessions and wrong audiences. |
| Tampering | Replaced source or concurrent edits | Verify immutable version and checksum before processing. Bind edits to source revision. Reject changed bytes and stale approvals. |
| Repudiation | Suppressed reveal event | Apply ADR 09. Simulate event-store failure and confirm no protected response escapes. |
| Information disclosure | Cross-branch vector hits, hidden PDF text or stale links | Enforce ADR 06 on every path. Test duplicate names, revoked grants, copied links, embedded text and export files. |
| Denial of service | Compressed image bomb or repeated batches | Bound decoded pixels, pages, CPU, memory, time, queue depth and per-user requests. Isolate parsers without outbound network. Verify oversized jobs stop while other cases progress. |
| Elevation of privilege | PDF instructions invoke tools or an admin self-grants file rights | Treat all page content as data. Restrict model output per ADR 01. Require independent approval for privileged grants. Verify injected instructions cannot change tools, identity or scope. |

## ADR 06 — Classify by exposure and authorize each disclosure

A single role check would expose entire branches and derived data. Apply ADR 04 to every query, job, download and citation, intersecting active role, branch, customer, loan, purpose and consent. Clear request context at transaction end. Deny missing context. Runtime roles cannot own tables or bypass policies. No direct browser access to storage.

| Proposed class | Examples | Handling |
|---|---|---|
| Restricted customer | Originals, scans, OCR, contacts, identifiers, balances, embeddings, queries, answers, consent, review data and reports | Same case controls across all copies. Limit workers to assigned stage and case. No model training or provider retention. |
| Restricted operations | Audit events, IPs, actor mappings and access grants | Separate oversight access. Audit reads of these records. |
| Secret | Keys, tokens, client credentials | Managed secret store or workload identity only. Never commit, trace or send to a model. |
| Internal | Non-identifying aggregate metrics and type definitions | Staff access by function. Suppress small groups that could identify a case. |

Proposed sandbox defaults grant officers intake and branch-scoped case views, analysts assigned file review and query, auditors scoped read-only documents and audit, and admins configuration only. Explicit grants separately control complete inventory, export, field reveal and original viewing. Deny self-review. Recheck grants after changes.

Display only the final four characters of PAN, Aadhaar, UPI and account identifiers behind a fixed mask. Hide shorter or equal-length values entirely. Apply this server-side to UI, citations, answers and exports. Keep PAN and Aadhaar projections masked. A field reveal is explicit, scoped, logged and temporary. It cannot authorize original access or full export. Withhold pages unless irreversible redaction is verified or original viewing is explicitly authorized and logged. Strip hidden layers and metadata from previews. Disable sensitive response caching. Emit no raw identifiers in logs, even after reveal. Neutralize CSV formulas including leading whitespace.

## ADR 07 — Separate key custody from data administration

Use regional managed KMS with distinct wrapping keys by environment and purpose for originals, database, backups and audit. Use a fresh AES-256-GCM data key per object version through a managed encryption library. Bind opaque scope and version IDs as authenticated context. Retain wrapped keys and key versions only. Use AES-256 storage encryption for database, temporary files, queues, indexes, telemetry and backups. Require TLS 1.2+ with peer verification on every network hop. Restrict storage, inference, recovery and monitoring to the approved region and deny other egress.

Separate key administrators from decrypting workloads. Audit key use. Rotate wrapping keys by approved schedule and rewrap retained keys before retirement. On suspected compromise revoke access, isolate affected versions and re-encrypt with new data keys. Verify restore before retiring prior keys. Never destroy a shared key for a single deletion. These controls add recovery work and require bank-approved custodians.

## ADR 08 — Revoke access before asynchronous erasure

Version consent evidence by subject, notice, purpose, scope, capture time, withdrawal time and status. Check purpose at intake and each subsequent use. Withdrawal blocks affected processing and prompts review of applicable retention obligations. Record policy version and expiry per document. No default legal period is assumed.

On verified deletion request or expiry, record a durable tombstone, block ordinary reads and jobs, invalidate inventory revisions and track per-store purge receipts. A documented hold records authority, scope, reviewer and review date. Restrict held copies to approved custodians and resume purge on release. Remove all versions, quarantine, previews, text, JSON, corrections, chunks, vectors, reports, caches, managed exports and associated wrapped object keys. Recompute surviving canonical references. Track downloaded copies through recipient controls because the platform cannot recall them.

Expire backups on an approved schedule. Keep a protected deletion ledger beyond the last affected restore point and replay it before restored services reconnect. Verify absence through retrieval and restore tests. Track delayed backup expiry separately from live removal. Escalate incomplete purges. Retain only separately justified audit evidence under ADR 09.

## ADR 09 — Make audit durable without recording customer content

Append an event for every upload attempt, classification, extraction, edit, query, view, denial, reveal, export, grant change, hold, deletion and audit access. Record unique event ID, UTC time, verified actor or service and initiating user when applicable, trusted source IP, opaque scope and revision references, purpose, action, outcome, reason code and trace ID. Exclude prompts, filenames, tokens, raw fields and document content. Restrict identity mappings and IPs under a separately approved lifecycle.

Commit mutation events with their changes. Record denied or rolled-back attempts independently. Require durable access recording before disclosure. Forward idempotently to independently administered immutable storage with time-bounded retention. Deny application updates and deletes. Reconcile event IDs and alert on gaps, forwarding backlog or anomalous reveals. Use payload-free step traces. Audit outages may temporarily block service.

## Bank security review checklist

All items remain open. Require evidence and owner sign-off before production.

- [ ] Privacy counsel confirms DPDP Act 2023 and applicable banking and identity rules, lawful purposes, notices, withdrawal, rights requests, grievance handling, breach response and processor contracts.
- [ ] Compliance approves retention periods, deletion deadlines, hold authority, backup expiry, audit IP handling and whether full identifier access is ever permitted.
- [ ] Security approves role and grant matrix, MFA, session lifetime, reviewer separation, export controls and periodic access reviews.
- [ ] Infrastructure verifies region, egress restrictions, vendor retention, TLS, encryption coverage, key rotation, recovery and deletion drills.
- [ ] QA demonstrates data-layer isolation, scanner failure containment, masking across channels, prompt-injection resistance, refusal behavior, audit integrity and revocation under concurrent requests.
- [ ] Independent review records evidence per BRD story and confirms zero high-severity findings. Any failed security or refusal test blocks merge.
