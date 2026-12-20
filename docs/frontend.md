# Frontend handoff

Read with [S01–S12](brd.md), [ADRs 01–05](architecture-review.md), [security](security-and-compliance.md) and [schema](data-and-schema.md). FastAPI serves the entry page at `/` and same-origin assets under `/static/`. No frontend build step or external asset host is needed.

## ADR UI-1 — Keep the browser out of authorization

Use server-provided permissions to display the applicable workspace. Server checks remain mandatory on every request. A plain HTML, CSS and JavaScript client avoids a package build and runtime CDN. It keeps session data in memory only, escapes document content as text and uses server-issued document references. Only the demo exposes role switching. No local storage, service worker or browser-side extraction is used. Navigation reloads scoped documents. A large deployment would require server pagination.

## ADR UI-2 — Review one source at a time

The desktop workspace pairs a masked page reconstruction with extracted fields. Narrow screens stack both panels. Pin the name and review exceptions while retaining original indices for edits. Source coordinates refer to the original page. Select a field to see its page and source coordinates. Amber, an icon and text indicate pending work. The selected row also has a left rule. A reviewer must attest to corrections and submit the current revision. Confirming high-confidence fields leaves pending fields untouched. Changing or rejecting evidence can invalidate prior passages. Review safe passages after field decisions are complete.

The server masks identifiers. Explicit field reveal lasts up to 15 seconds. Unmasked original preview requires a separate grant and confirmation, and closes after 45 seconds. Hiding the tab clears disclosures. Downloads require separate confirmation and remain under the recipient's control. Reviewers must use the original to resolve uncertain transcriptions. Without original access they should escalate. A reconstructed preview alone cannot independently verify OCR.

## ADR UI-3 — Scope interactions to a loan

Officers can select multiple synthetic files. Submit them sequentially to isolate individual transport failures and bound request sizes. Keep the workspace open until intake finishes. Loan files shows processing outcomes and accepted exports. Agent questions stay within the selected loan. Opening a numbered citation reloads the authorized document list and looks for an accepted field on the cited page. Changed or inaccessible references fail closed. The overview reports current backlog and available held-out metrics separately. Auditor and administrator screens use separate endpoints. Policy submissions need independent approval as described in the authentication handoff.

## Browser validation

A headless Chromium smoke run against the local synthetic demo exercised the analyst queue, masked reveal and hide, correction dialog, confirmation and rendering of an original, a mixed question and citation navigation, the dashboard, role switching, officer upload screen, administration and audit views. The review workspace fit both 1366 and 375 CSS pixels. Browser smoke checks do not establish authorization, accessibility conformance, live SSO or release readiness.

A second run against an isolated demo database submitted an attested correction and approved the remaining field. The visible queue dropped from three files to two. A two-file upload reported a malformed PDF as failed and a synthetic PNG as processing. This checks intake responses only.
