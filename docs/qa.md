# QA and evaluation handoff

Run from the repository root after installing the project dependencies. Use trusted synthetic inputs only. The API integration suite and HTTP benchmark create isolated PostgreSQL clusters and private local files. They never require a running copy of the app.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python synthetic.py
.venv/bin/python evaluate.py --workers 4
.venv/bin/python load_test.py
```

## Acceptance test plan

| BRD | Automated evidence | Further assurance required |
|---|---|---|
| S01, S05 | Ingestion tests cover limits, formats, scanner failures, isolation, tamper rejection and encryption. API tests exercise a mixed batch, retry, post-upload state, page access and offline purge. | Live scanner with current signatures, TLS, crash recovery, object storage and backup restoration. |
| S02–S04 | Test extraction rules, threshold boundaries, invalid identifiers, evidence locations and model limits. Score rendered originals before review. Verify pending UPI refusal, independent approval, stale edits and masked exports through HTTP. | Blind human annotation of post-review accuracy and timing. Reviewer ergonomics across device sizes. |
| S06–S08 | Unit and HTTP cases cover typed and mixed requests, cross-scope selectors, unavailable facts, pending evidence, partial answers, stale search and dual-source missing-document proofs. The API test uploads a PDF with both visible and hidden instructions and compares the same cited answer before and after. | Extend to held-out paraphrases, conflicting source authority, multilingual attacks and operational load. |
| S09–S12 | Exercise mock OIDC claims and revocation, RLS, masking, authorization denial, audit failure, role changes, expired records, withdrawal and deletion. Inspect the citation page, JSON and CSV. | Bank identity federation, immutable external audit, approved lifecycle and consent workflows, operator separation, region and key custody. |

A security or refusal failure blocks merge. All BRD gates, independent security review and the accuracy targets remain mandatory for release. Automated samples cannot establish absence of vulnerabilities or legal compliance.

## ADR QA1 — Score source transcriptions before review

The manifest must include 720 distinct paths and 240 distinct customers, with no customer shared across splits. Verify each file checksum. Pass the file bytes through the isolated parser and extractor without access to its labels, then compare one field occurrence and page against the printed truth. Missing values, duplicate extractions and unreadable pages cannot count as correct. Compare identifier strings exactly including zeros and case. Normalize whitespace and Unicode NFC for prose. Compare INR values as decimals. Malformed printed values are still transcription targets. Scoring them separately from eligibility prevents a validator from hiding OCR errors.

Read split-level counts from `.local/evaluation.json`. Per-field metrics include support, exact matches, missed values, false positives on absent fields, review rate and incorrect automatic acceptance. `.local/accuracy.json` feeds the dashboard with held-out ratios. A missing target or ratio below threshold causes exit 1 after writing both reports. These files contain counts and ratios only. The synthetic truth stays outside the rack. No reviewer corrections or genuine customer records were used.

## ADR QA2 — Time a real HTTP client

A fresh loopback server receives 100 queries scheduled at 10 requests per second with five background intake jobs submitted two seconds apart. The mix is 70 structured, 20 narrative and 10 mixed queries. Measure HTTP duration including authorization, evidence selection, audit and response decoding. Validate required citations and the exact expected quote for narrative claims. Use nearest-rank p95 over successful requests. Any request error, bad answer shape, failed upload submission or p95 of at least five seconds fails the run. This short synthetic benchmark cannot measure monthly availability or sustained production capacity.

## Observed results

All 99 tests passed, including rejection of mismatched loan references, masked disclosure, receipt rollback, consent withdrawal, hold enforcement, PostgreSQL snapshot recovery, correction feedback and request size auditing. Starlette and Authlib emitted two HTTP client deprecation warnings. A separate HTTP run passed 100 of 100 queries at 25.3 ms p95 with five background uploads. The demo used a simulated malware scanner, mocked federation in unit tests and real PostgreSQL, pgvector and OCR.

All three runs used the same 720 fixtures and thresholds. The first run matched 108 of 112 held-out UPI IDs and 65 of 80 emails. Whole-line rereading brought those counts to 109 and 80. After a development example showed enlarged letters could split, ADR IN-5 added an isolated word crop. The final results below include that change. The measurements are repeated checks on a fixed synthetic benchmark. They provide no assurance for other layouts. Use new, independently labeled examples before broader validation.

Classification matched 720 of 720 files. The evaluator scored 360 development, 120 calibration and 240 held-out forms. Target fields below threshold in the final run — none. Incorrect loan references passing the extractor gate are checked again against the selected case before any publication. The rates below measure transcription before review. The UI tracks human feedback on scoped records separately. An independent post-review accuracy measurement is outstanding.

| Held-out field | Correct / printed | Exact match | Target | Pending | False positives | Incorrect auto |
|---|---:|---:|---:|---:|---:|---:|
| aadhaar | 80 / 80 | 100.00% | — | 4 | 0 | 0 |
| account_number | 120 / 120 | 100.00% | 98% | 0 | 0 | 0 |
| address | 160 / 160 | 100.00% | 90% | 0 | 0 | 0 |
| email | 80 / 80 | 100.00% | — | 22 | 0 | 0 |
| full_name | 220 / 220 | 100.00% | 95% | 0 | 0 | 0 |
| ifsc | 120 / 120 | 100.00% | 98% | 96 | 0 | 0 |
| interest_rate | 20 / 20 | 100.00% | — | 0 | 0 | 0 |
| loan_id | 97 / 100 | 97.00% | — | 5 | 0 | 3 |
| pan | 80 / 80 | 100.00% | — | 2 | 0 | 0 |
| phone | 80 / 80 | 100.00% | — | 0 | 0 | 0 |
| product_type | 100 / 100 | 100.00% | — | 0 | 0 | 0 |
| requested_amount | 80 / 80 | 100.00% | 95% | 0 | 0 | 0 |
| sanction_date | 20 / 20 | 100.00% | — | 0 | 0 | 0 |
| sanctioned_amount | 20 / 20 | 100.00% | 95% | 0 | 0 | 0 |
| statement_amount | 40 / 40 | 100.00% | 95% | 0 | 0 | 0 |
| statement_date | 40 / 40 | 100.00% | — | 0 | 0 | 0 |
| status | 20 / 20 | 100.00% | — | 0 | 0 | 0 |
| tenure_months | 100 / 100 | 100.00% | — | 0 | 0 | 0 |
| upi_id | 112 / 112 | 100.00% | 98% | 9 | 0 | 0 |

[Machine-readable evaluation](evaluation.json) includes every split and the final load result. See the [review](review.md) for the merge gate.
