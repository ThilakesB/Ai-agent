# Authentication and audit handoff

The synthetic implementation follows [ADR 04](architecture-review.md) and [ADRs 06–09](security-and-compliance.md). The following choices are limited to this sandbox. Keep operator credentials, private keys and grant files outside the checkout.

## ADR AUTH 1 — Single-process sessions and independent authorization

Use a single FastAPI worker with opaque random cookies and in-memory sessions. This makes logout and single-use OIDC state straightforward. A process restart clears sessions. A deployment with replicas would need a shared, protected session store. Request origin checks reject cross-site writes. The service relies on a trusted ingress and requires externally configured TLS 1.2 or later. Disable untrusted proxy header processing and URL access logs, especially for authentication callbacks.

- Explicit `RACK_DEMO=1` selects local synthetic mode. Every visitor can switch among all four demo identities using POST `/api/demo/{role}`. The default is analyst. The sandbox permits plain HTTP on loopback and does not authenticate people. Never expose this mode on a shared network.
- Otherwise configure `RACK_OIDC_ISSUER` with the precise HTTPS issuer, `RACK_PUBLIC_URL` with the HTTPS application origin, and inject `RACK_OIDC_CLIENT_ID` and `RACK_OIDC_CLIENT_SECRET`. Register the origin followed by `/auth/callback` as the exact redirect URI. GET `/login` starts the Authlib authorization code flow with S256 PKCE, state and nonce. The client validates discovery, HTTPS endpoints, signature, issuer, audience and expiry. Allow RS256, ES256 or PS256. No ID or access token is persisted. Cookies are Secure, HttpOnly and SameSite Lax. The session expires after 15 minutes or earlier at token expiry. POST `/logout` clears the local session. POST requires the matching Origin. Live bank identity federation remains unverified.
- Set `RACK_GRANTS_FILE` to a read-only JSON object mapping trusted issuer subjects to grants. For example, a synthetic subject could have the grant below. Replace the Unix expiration with a short approved deadline. Require unique opaque actor IDs and atomically replace the entire file on grant updates. The server rereads grants on every request. No roles are accepted from the browser or arbitrary token claims.

```json
{"synthetic-subject":{"id":"staff-002","branch":"014","role":"analyst","loans":["L001"],"allow":["inventory"],"expires_at":1893456000}}
```

GET `/api/me` returns the current projection. Officers have view and upload. Analysts have view, query and review. Inventory, reveal, original and masked export each require a separate analyst allow entry outside demo. Demo analysts receive all four for testing. Auditors have view and audit. Admins only have admin permission, with no loan access. The rack independently enforces scope. Sensitive projections show a fixed mask plus at most four trailing characters. Short identifiers are hidden completely.

## ADR AUTH 2 — Versioned admin proposals

GET `/api/admin` provides branch-scoped actor summaries and change requests. POST there accepts role, retention, document_type or suspend with a target and value. Never return issuer subjects. Reject self-modification. Log changes and append encrypted versions. Role increases and policy proposals stay pending until a separate operator reviews and provisions the approved configuration. There is no automated approval workflow. An OIDC suspension blocks the target's next request in the same branch. The sandbox supports no automatic reinstatement. Demo proposals have no effect on identities. This avoids self-elevation while demonstrating administrative review.

## ADR AUTH 3 — Local durable audit before disclosure

The API calls `audit(user, ip, action, outcome, scope_id)` using server-issued references and machine codes only. Never pass filenames, free text, fields, tokens or prompts. The session middleware supplies a trace ID and logs API denials. Log audit reads before returning `events(user)`. Only auditors can read events from their branch. Server administrators must separately authorize audit oversight for that entire branch.

The local SQLite journal commits with full synchronization and rejects application updates and deletes using triggers. Each encrypted event uses AES-256-GCM and authenticated sequence position. Demo generates a private audit key in RACK_DIR. For OIDC provide `RACK_AUDIT_KEY_FILE` pointing to 32 random bytes in a private file with mode 0600 on a protected volume. Use a separate directory per environment. Key loss makes historical entries unreadable. Audit write failure blocks protected responses with HTTP 503.

Before production replace the local journal with a transactional outbox and an independently controlled immutable sink, reconcile delivery and verify a bank-approved lifecycle. A filesystem administrator can replace local state. The local audit and PostgreSQL writes are not one transaction. The sandbox lacks independent retention enforcement, KMS custody, replica failover and provider logout.

Run `.venv/bin/python -m pytest -q tests/test_auth.py`. The tests exercise locally signed OIDC redirects with mocked HTTPS responses, invalid audience, issuer, nonce and expiry, state replay, grant revocation, branch isolation, admin proposal restrictions, masking, encrypted audit records and fail-closed behavior.
