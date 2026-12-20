# Independent review of Rack + Agent

**Merge blocked.** All twelve story groups pass for the tested synthetic workflow. Deployment findings R3, R5 and R6 remain open, including independent custody of the journal used for recovery. The automated injection and refusal checks passed. No production or legal approval is implied. A security or refusal failure independently blocks merge, even if all accuracy targets pass.

## Scope and evidence

Reviewed the [BRD](brd.md), [architecture](architecture-review.md), [security checklist](security-and-compliance.md), [approved schema](data-and-schema.md), six build handoffs and [QA evidence](qa.md). Reviewed the Python API, SQL migration, local OCR, evidence validation, retrieval and query code, user interface, grant management, deletion and tests. The review used invented records only. The independent review rechecked [ADRs I1–I6](integration.md) against the source and regression tests. The final run of `.venv/bin/python -m pytest -q` passed 99 tests with two HTTP client deprecation warnings. Evidence includes staged recovery, wrong-case rejection, feedback, transaction rollback, audit on oversized requests, hold enforcement, consent withdrawal and a PostgreSQL restore drill. A passing sample cannot establish controls absent from the implementation.

## Acceptance decisions

A pass here applies to the synthetic workflow exercised. A failure indicates a missing or incomplete required behavior. Unverified external controls remain open even when the corresponding local story passes.

| Story | Decision | Evidence and gap |
|---|---|---|
| S01 Intake | Pass | [Ingestion](ingestion.md) and API tests cover mixed batches, exact size boundary, signatures, image formats, scan ordering, repeated files, partial failure and recovery. Live scanner operation remains unverified. |
| S02 Classification | Pass | Extraction tests exercise both sides of 0.85 and all five headings. QA classified all 720 synthetic documents correctly. Confidence uses heuristics and requires calibration on other layouts. |
| S03 Field extraction | Pass | [Extraction](extraction.md) and tests preserve normalized coordinates, page, confidence, printed value and invalid readings for review. The separate accuracy gate below governs transcription quality. |
| S04 Review | Pass | The [review UI](frontend.md) and API require source access and a current revision. Tests confirm decisions and corrected readings remain in encrypted history. The dashboard counts scoped corrections separately from held-out accuracy. Reviewer accuracy itself is unmeasured. |
| S05 Rack | Pass | [Rack](rack.md) tests cover ciphertext integrity, case references, independent review, deletion and reviewed vector ranking. A printed loan mismatch now blocks source access. See R1. |
| S06 Query | Pass | [Query](query.md) tests cover scope, exact fields, mixed questions and reviewed passages. A case selector is mandatory. No unrestricted natural-language capability is claimed. |
| S07 Evidence and refusal | Pass | Unit and API tests deny unknown, restricted and unsupported requests and malicious document instructions. They verify numbered evidence links and missing parts. See R4 for changed-source limitations. |
| S08 Missing files | Pass | The synthetic checklist and inventory agree on case state, distinguish pending from missing and supply two citations. The tool refuses incomplete or inconsistent snapshots. New products require approved checklists. |
| S09 Audit | Pass | [Auth](auth.md) tests cover local events, denials and scoped reads. An auditor sees a committed document edit only when the PostgreSQL receipt matches its journal event. The rollback test confirms failed revisions have no receipt. R3 covers the remaining infrastructure risk. |
| S10 Export | Pass | API tests check both formats, masked UPI and exclusion of pending readings. CSV rendering guards formula prefixes. R2 covers shared disclosure checks. |
| S11 Access | Pass | Forced row security, role grants, revocation and default masks are exercised. R1 and R2 were addressed for the synthetic workflow. |
| S12 Lifecycle | Pass | The database enforces scoped synthetic consent. Withdrawal survives reinitialization and blocks access before removal. Tests exercise deletion, expiry, hold, release and custodian denial. The [restore drill](../tests/test_rack.py) confirms pre-service replay removes a deleted record, its original and its search hit from a restored snapshot. Administrative proposals require separate policy provisioning. |

## Findings

- **R1 High, resolved for printed loan references.** The initial API left a mismatched document visible for review. It now purges the original and fails the job. The API test verifies an empty field list and denied original, preview and reveal. Staff must still verify identity on documents with no legible case reference.
- **R2 High, resolved for tested labels.** The original projection trusted labels on malformed rows. Validation now withholds malformed values, filters identifier-like address fragments and blocks unsafe instructions. Review requires the original grant. The regression covers unsafe labels and rejected edits. Broader disclosure testing is required for new layouts.
- **R3 High for deployment, audit integrity.** Document write attempts now have transaction-linked receipts. The append-only journal retains unmatched attempts. Tests cover successful corrections, rejected stale revisions, auditor isolation and HTTP 413 denials. The local journal lacks an independently administered immutable sink. Verify external reconciliation and recovery before deployment. Administrative and consent events lack the document receipt mechanism.
- **R4 Medium, resolved in the browser.** The API includes evidence revisions and the browser compares them with a refreshed case view before opening a source. Inventory and checklist IDs incorporate the current case revision hash.
- **R5 High for deployment, data protection.** The demo marker check provides no malware protection. Role switching, local key files, shared bootstrap credentials, unverified temporary storage encryption and a parser under the service account must remain restricted to an isolated synthetic demo. Verify workload and key separation, storage, malware scanning and TLS independently.
- **R6 High for deployment, privacy.** A fixed 30-day sandbox deadline is a fixture assumption. The new operator commands implement synthetic withdrawal and one hold per loan. Holds block ordinary processing and deletion until explicit release. Verified deletion requests blocked by a hold need resubmission. Establish approved retention, notice, hold and recipient policies. The local replay assumes a current retained journal. Separately administer an immutable deletion ledger and verify recovery from bank-managed backups before handling any customer data.

## Restore evidence

The drill saved a PostgreSQL schema snapshot with pg_dump and copied an encrypted original before deleting the live document. It restored the pre-deletion snapshot in an isolated database and verified offline that the record and original were present. [Startup](../app.py) invokes [replay](../lifecycle.py) before job recovery, seeding or serving requests. The test called that same function, checked the record, original and reviewed passage were gone, and verified that repeating replay made no additional deletions. A missing journal on a populated database raised an error. The drill retained the current journal and key separately from the restored data. It does not establish safety after simultaneous rollback of the journal or verify physical backup expiry.

## Quantitative gates

The [final evaluation](evaluation.json) classified all 720 files correctly. On 240 held-out documents, all specified accuracy thresholds passed. UPI improved from 108/112 in the initial run to 112/112, including nine readings routed to human review. Account numbers and IFSC each matched 120/120. Names matched 220/220, addresses 160/160 and reported amount fields 140/140 combined. IFSC required review in 96 of 120 cases. These results cover a narrow synthetic template set. The same split was measured multiple times, so use an independent corpus before making a broader accuracy claim.

Loan references, a separate measure, scored 97/100. Three incorrect readings cleared the extractor threshold. The API rejects detected mismatches against the selected case. Test additional layouts and ambiguous identities before relying on that check.

The final [HTTP test](qa.md) passed 100 queries at 10 requests per second with five background uploads. Query p95 was 25.3 ms, below the five-second target. Monthly 99.5% availability and human review accuracy remain unmeasured.

## Bank checklist disposition

- **Privacy and compliance open.** Bank counsel must confirm DPDP applicability, identity restrictions, notice, rights handling, incident response and processor contracts. Compliance must approve retention, holds, deletion deadlines, full-view entitlements and audit IP retention.
- **Security and infrastructure open.** Verify the grant matrix, MFA, live OIDC, key custody and rotation, scanner signatures, regional hosting and inference, restricted egress, backup recovery, encrypted volumes and TLS 1.2 or later. A loopback benchmark supplies no such evidence.
- **QA partially verified.** Tests cover synthetic row isolation, scan failures, injection, refusal, masking, revocation between requests, offline purge and recovery. Document receipt rollback and consent withdrawal are covered. Concurrent revocation during active work, external audit recovery, bank-managed backup restore and realistic policy approval need evidence.
- **Review gate failed.** Resolve findings, rerun regression and benchmark checks, update this disposition and obtain owner sign-off. No merge or deployment was performed.
