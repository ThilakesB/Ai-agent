# Query agent

The synthetic implementation of [S06–S08](brd.md) follows [ADR 01](architecture-review.md) and [ADR 06](security-and-compliance.md). The public entry point is `query.answer`. Only the API supplies the principal, selected loan, masked case snapshot, search function and optional trace ID. The user supplies a question.

## ADR Q1 — Constrain the planner to supported English requests

The deterministic planner implements the policy recorded in `query.SYSTEM_PROMPT` without a hosted model. Pattern matching reduces coverage of paraphrases but makes tool choice independent of retrieved text. The policy is an interface contract for future model adapters. Any such adapter must still pass validated plans to the same tools and renderer.

Choose the loan in the authorized case selector before asking. This resolves names shared by multiple loans. A named request must match the current case's accepted full name or a case ID. Unrecognized selectors and unsupported wording generally result in a refusal. The planner does not perform global identity resolution. The API must enforce authorization at read and disclosure, issue the masked snapshot from current evidence, block conflicts before masking and audit queries and citation views.

| Example request | Tool path |
|---|---|
| Show the loan details and UPI ID for customer Ravi Kumar | get_customer and get_loan read exact fields via get_extraction. |
| What is the requested amount and the sanctioned amount? | get_loan keeps each amount distinct. |
| What does the sanction letter say about early repayment? | search_documents runs scoped hybrid retrieval and checks the returned passage against the reviewed snapshot. |
| What is the interest rate and what are the repayment terms? | Both paths run. A missing rate cannot be filled from narrative. |
| Which documents are missing for this loan? | list_missing_documents verifies the checklist and inventory against the case. |

## ADR Q2 — Render only evidence that passes disclosure checks

The renderer prints masked fields or a single reviewed passage verbatim. The API returns plain text and a citations array. Each one-based bracketed number indexes the supporting document ID, one-based page and field name. Conflicts, missing provenance and unsupported values are withheld. Supported parts remain available with a separate list of unavailable fields. Pure refusals have an empty citations array. Retrieval exceptions propagate as service failures.

Only principals with inventory permission can receive checklist answers. The server generates the current versioned checklist and dated inventory together from the authorized case. Each required type has an accepted field in both documents. The query tool verifies counts by type against source states, distinguishes pending from missing and cites both rows. Failed or processing intake, missing evidence or inconsistent rows suppress this answer.

The planner accepts a bounded English vocabulary. It can reject valid requests and cannot infer the meaning of arbitrary qualifiers. Narrative support excludes digit-bearing passages to reduce exposure of identifiers and amounts. Address broader coverage with independently reviewed templates and regression tests before enabling new topics. Trace events use the `query` logger at INFO with only step name and correlation ID as additional fields.

## Verification

Run `python -m pytest -q tests/test_query.py` from the checkout. The 25 cases cover typed lookups, ambiguous or unknown selectors, conflicts, pending and rejected evidence, masking, provenance, mixed queries, stale search hits, instruction-like passages, service failures, trace minimization and checklist authorization. API, storage, document parsing and load verification belong to the separate end-to-end evaluation.
