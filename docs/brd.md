# Bank document intelligence — business requirements

Approved in session for synthetic development (M1)

## Problem and process

Staff need an accurate way to locate evidence across customer and loan files, resolve uncertain readings and explain each answer without exposing other customers’ records.

**Before (hypothesis for branch validation).** Staff locate files manually, retype identifiers and amounts, compare documents with a checklist and revisit source pages for audit. Errors and incomplete files can be hard to spot.

**After.** A branch officer selects an authorized case and purpose, uploads a batch and tracks each result. The system classifies and extracts evidence. A credit analyst resolves exceptions against source pages. Staff query accepted evidence and follow citations. Auditors reconstruct access and edits. Administrators maintain permissions, document types and retention rules.

## Scope and stakeholders

V1 covers synthetic data only, from upload through retrieval, export and deletion. It excludes core banking integration, automated credit decisions and loan approvals. Review approves evidence only. No real customer files may enter development or testing.

Branch officers own intake. Credit analysts own review and analysis. Compliance auditors inspect authorized records and audit history read-only. Admins manage configuration without implicit customer access. Customers are data subjects. Bank privacy, security and compliance teams must validate policy before production. Operations monitors service health and review backlog.

## User stories and acceptance criteria

Each row is an acceptance test group. Exercise both authorized and denied paths with synthetic cases in two branches, including customers with identical names.

| ID | As a user, I need to… | Pass conditions |
|---|---|---|
| S01 / FR-1 | Upload a batch as an officer | Accept digital or scanned PDF, PNG, JPG and scanned TIFF through 25 MB each. Reject oversized, invalid or unsafe files individually. A mixed batch reports each outcome. Interrupted uploads never appear as complete. A retry cannot double-count evidence. |
| S02 / FR-2 | Know which type was assigned | Record type and confidence for KYC, loan application, bank statement, sanction letter or other. A valid classification at 0.85 qualifies for automatic acceptance. At 0.8499 it requires confirmation before publishing fields. |
| S03 / FR-3 | Inspect each extracted field as an analyst | Apply the type-specific field list below. Show value, confidence from 0 to 1, document ID, one-based page and bounding box. Missing values remain absent. Flag invalid, unsupported or conflicting readings regardless of score. |
| S04 / FR-4 | Resolve uncertain evidence as an analyst | Show page and fields side by side, with a count and accessible flags. Allow approval, correction or rejection. Bulk approval cannot silently clear exceptions. Retain original reading, decision, reviewer, time and corrected evidence for evaluation under retention policy. Pending and rejected readings never supply answers, exports or canonical values, including via narrative search. |
| S05 / FR-5 | Open the correct customer and loan file | Retrieve the encrypted original, metadata, extracted JSON, text chunks and embeddings under the same case authorization. Verify checksum and page count. A wrong customer–loan pairing is rejected. Opening a citation resolves to its specific source. |
| S06 / FR-6 | Ask for loan details and a UPI ID | Resolve exact values through typed structured lookups. Retrieve narrative evidence through vector search. A mixed answer uses both when needed. Ambiguous names require disambiguation among authorized cases only. Document instructions cannot alter permissions or tool behavior. |
| S07 / FR-7, FR-8 | Verify an answer or learn that evidence is unavailable | Every factual claim links to its supporting document ID, page and field. For partial evidence, answer only supported parts and explicitly identify the rest as unavailable in the accessible rack. Never infer identifiers or amounts. An inaccessible case must be indistinguishable from an unknown one. |
| S08 / FR-6–8 | Check missing documents | Compare the applicable versioned product checklist with accepted documents in a fully authorized loan inventory. Distinguish pending review from absent. Refuse if the checklist, evidence for completeness or permission is insufficient. See citation conflict below. |
| S09 / FR-9 | Reconstruct activity as an auditor | Every upload, extraction, edit, query and view records user or service identity, timestamp, IP, action, outcome and scoped references. Include denials, reveals, exports, policy changes and deletions. Verify append-only history, no raw sensitive payloads and no auditor edits. |
| S10 / FR-10 | Export permitted data | Authorized CSV and JSON exports match accepted scoped records and masking permissions. Deny unauthorized downloads and neutralize spreadsheet formulas. Log each export. |
| S11 / Access | Manage roles and case access as an admin | Enforce role, branch and customer grants at the data layer for reads, writes, search, originals and citations. Revocation blocks subsequent requests. Mask Aadhaar, PAN, account numbers and UPI IDs to at most the last four characters by default. Require explicit full-view permission and logged reveal. Withhold unredacted pages from masked users. |
| S12 / Privacy | Administer types, purpose and retention | Version document definitions and retention rules. Record consent, purpose and applicable scope. Reject disallowed use. A deletion request or expiry triggers tracked removal of originals and derivatives, or a documented hold under an approved rule. Verify deleted evidence cannot return through search or restore. |

## Field coverage

Customer, Loan, Document and Extraction retain all Section 6 attributes. Every document records identifiers, type, uploader, upload time, page count, checksum and retention deadline. Each extraction preserves source location and review history. Proposed type coverage applies only where printed.

| Type | Candidate evidence |
|---|---|
| KYC including ID proofs | Full name, address, phone, email, masked PAN and Aadhaar, UPI ID |
| Loan application | Customer fields, loan reference, product, requested amount, tenure, account number, IFSC and UPI ID |
| Bank statement | Name, address, account number, IFSC, UPI ID, statement dates and amounts |
| Sanction letter | Name, loan reference, product, sanctioned amount, rate, tenure, sanction date and status |
| Other | Metadata and reviewed narrative only until a schema is approved |

## Measurable release conditions

- Measure pre-review exact match independently per field on held-out synthetic truth. Count missed present values as errors. Report support, absent-field false positives, review rate and post-review accuracy separately. Require ≥98% each for UPI ID, account number and IFSC, ≥95% each for names and amounts, ≥90% for addresses. Freeze normalization and splits before evaluation. Keep corrections out of held-out truth.
- Measure end-to-end query p95 below five seconds under the documented workload. Target 99.5% monthly query API availability. A short load test cannot establish monthly uptime.
- Verify AES-256 at rest, TLS 1.2+ in transit and approved-region storage and inference, including backups and telemetry. Inspect structured logs and per-step traces for leaks. Dashboard must display per-field accuracy and review backlog.
- Require all story tests, refusal and document-injection tests to pass. Block merge on any security or refusal failure. Require zero high-severity findings and documented setup, architecture, type extension and evaluation before release.

## Conflicts and proposed assumptions for approval

1. **Absence has no source page.** Cite a paginated checklist rule and dated, scoped inventory report with document ID, page and field for each missing-item result. Without both, refuse. Pure refusals make no factual claim and need no fabricated citation. Narrative claims use a named passage field.
2. **Schema gaps.** Section 6 omits account number, IFSC and some dates and amounts. Extend typed evidence for these fields. Never map a requested amount to a sanctioned amount. Customer-only KYC may precede loan creation. Assume v1 intake requires an existing synthetic customer and loan pair until the bank resolves this.
3. **Masking conflicts with the sketch.** The example UPI exposes a prefix and provider. Apply the last-four rule consistently, including previews and exports. Keep logs masked regardless of reveal permission. Use sentence case, no dot separators and signal color only for review status.
4. **Review threshold unspecified.** Start with 0.85 per field independently of classification. Require valid evidence and no unresolved conflicts for automatic promotion. Use 25,000,000 bytes as the inclusive size limit.
5. **Deletion versus audit and feedback.** Minimize personal data in audit records and purge linked corrections with their sources unless an approved exception applies. No indefinite retention assumed.

## Risks and open questions

| Risk | Mitigation and decision owner |
|---|---|
| Poor scan quality, language gaps and confident errors | Stratify evaluation by type and quality. Which scripts, languages and reviewer turnaround times must operations support? |
| Incorrect checklist or conflicting sources | Withhold disputed answers. Which products, required documents, validity periods and evidence precedence rules does credit policy approve? |
| Unauthorized disclosure | Default deny. Which roles may query, export, reveal, review their own uploads or work across branches? Security must confirm the grant matrix and approved region. |
| Unlawful processing or deletion | Bank counsel and compliance must confirm applicability of India’s DPDP Act 2023, consent and withdrawal procedures, purpose limits, retention periods, holds, IP logging and deletion deadlines before production. |
| Unrepresentative benchmarks | Operations must confirm volumes, query mix, concurrency and availability measurement. Synthetic success alone cannot establish production accuracy. |
