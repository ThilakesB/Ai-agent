"""Encrypted, case-scoped synthetic rack. Identity always comes from the server."""

import hashlib
import json
import math
import os
import re
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Conflict(ValueError):
    """Document revision changed. Reload before attempting another edit."""


def _key_path():
    return Path(os.environ.get("RACK_DIR", ".local")) / "rack.key"


def init():
    """Bootstrap a dedicated PostgreSQL database. Invoke before starting workers."""
    path = _key_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    migration = Path(__file__).with_name("migrations") / "sandbox.sql"
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(61401)")
        conn.execute(migration.read_text())
        if os.getenv("RACK_DEMO") == "1":
            conn.execute("""INSERT INTO sandbox.consent (loan_id,purpose,notice_version,evidence_ref)
                SELECT l,'synthetic_review','synthetic-v1','generated-demo-'||l
                FROM unnest(ARRAY['L001','L002','L003']) AS l
                ON CONFLICT DO NOTHING""")
        if not path.exists():
            if conn.execute(
                "SELECT EXISTS(SELECT FROM sandbox.document WHERE payload IS NOT NULL)"
            ).fetchone()[0]:
                raise RuntimeError("Restore the original rack key before starting")
            with os.fdopen(
                os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as f:
                f.write(AESGCM.generate_key(bit_length=256))
        _cipher()


def _cipher():
    if _key_path().stat().st_mode & 0o077:
        raise PermissionError("Rack key must be private")
    key = _key_path().read_bytes()
    if len(key) != 32:
        raise ValueError("Invalid rack key")
    return AESGCM(key)


@contextmanager
def _session(user, event_id=None):
    loans = user.get("loans")
    if not isinstance(loans, (list, tuple, set)) or not all(
        isinstance(l, str) for l in loans
    ):
        loans = []
    context = (
        user.get("id") or "",
        user.get("role") or "",
        user.get("branch") or "",
        json.dumps(list(loans)),
    )
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("SET LOCAL ROLE rack_sandbox_runtime")
        conn.execute(
            """
            SELECT set_config('rack.actor',%s,true), set_config('rack.role',%s,true),
                   set_config('rack.branch',%s,true), set_config('rack.loans',%s,true)
        """,
            context,
        )
        if event_id:
            conn.execute("SELECT set_config('rack.event',%s,true)", (event_id,))
        yield conn


def _encode(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def save(user, doc, event_id=None):
    """Insert or compare-and-swap. Set doc['revision'] only after commit."""
    revision = doc.get("revision", 0)
    scope = tuple(doc[k] for k in ("document_id", "branch", "loan_id", "customer_id"))
    status = doc["status"]
    if status == "deleted" or user.get("role") not in ("officer", "analyst"):
        raise PermissionError("Write denied")
    data = dict(doc, revision=revision + 1)
    passages = _index(data) if status == "accepted" else []
    nonce = os.urandom(12)
    payload = nonce + _cipher().encrypt(
        nonce, _encode([data, passages]), _encode((*scope, revision + 1, status))
    )
    try:
        with _session(user, event_id) as conn:
            if not revision:
                conn.execute(
                    """
                    INSERT INTO sandbox.document(document_id,branch,loan_id,customer_id,revision,status,payload)
                    VALUES (%s,%s,%s,%s,1,%s,%s)
                """,
                    (*scope, status, payload),
                )
            else:
                changed = conn.execute(
                    """
                    UPDATE sandbox.document SET revision=revision+1,status=%s,payload=%s,changed_at=clock_timestamp()
                    WHERE document_id=%s AND branch=%s AND loan_id=%s AND customer_id=%s AND revision=%s
                """,
                    (status, payload, *scope, revision),
                )
                if not changed.rowcount:
                    raise Conflict("Cannot update document")
    except psycopg.errors.InsufficientPrivilege:
        raise PermissionError("Write denied") from None
    except psycopg.errors.UniqueViolation:
        raise Conflict("Cannot insert document") from None
    doc["revision"] = revision + 1


def _read(conn, loan_id=None, document_id=None, accepted=False):
    clause = ["status<>'deleted'"]
    values = []
    if loan_id is not None:
        clause.append("loan_id=%s")
        values.append(loan_id)
    if document_id is not None:
        clause.append("document_id=%s")
        values.append(document_id)
    if accepted:
        clause.append("status='accepted'")
    cipher = _cipher()
    query = (
        """
        SELECT document_id,branch,loan_id,customer_id,revision,status,payload
        FROM sandbox.document WHERE """
        + " AND ".join(clause)
        + " ORDER BY changed_at DESC, document_id"
    )
    for *scope, payload in conn.execute(query, values):
        doc, index = json.loads(
            cipher.decrypt(payload[:12], payload[12:], _encode(scope))
        )
        if doc.get("retention_until") and datetime.fromisoformat(
            doc["retention_until"]
        ) <= datetime.now(timezone.utc):
            continue
        if (
            doc.get("purpose", "synthetic_review") != "synthetic_review"
            or doc.get("consent", "synthetic-v1") != "synthetic-v1"
        ):
            continue
        yield doc, index


def documents(user, loan_id=None):
    if user.get("role") == "custodian":
        return []
    with _session(user) as conn:
        return [doc for doc, _ in _read(conn, loan_id=loan_id)]


def get(user, document_id):
    if not document_id or user.get("role") == "custodian":
        return None
    with _session(user) as conn:
        return next((doc for doc, _ in _read(conn, document_id=document_id)), None)


def delete(user, document_id, event_id=None):
    if user.get("role") != "custodian":
        raise PermissionError("Deletion denied")
    with _session(user, event_id) as conn:
        return bool(
            conn.execute(
                """
            UPDATE sandbox.document SET revision=revision+1,status='deleted',payload=NULL,
            changed_at=clock_timestamp() WHERE document_id=%s AND status<>'deleted'
        """,
                (document_id,),
            ).rowcount
        )


# Version 1 local feature-hashing encoder. No queries leave the service.
_GROUPS = [
    "repayment repayments repay repaying payment payments installment installments instalment instalments emi emis",
    "collateral security pledge pledged",
    "guarantee guarantor guarantors guarantees",
    "prepayment foreclosure prepay preclosure",
    "term terms condition conditions",
    "penalty penalties charges charge fee fees",
    "allowed permitted allow permit",
]
_ALIASES = {word: group.split()[0] for group in _GROUPS for word in group.split()}
_STOP = set(
    """what which how when where why who that the and for are was has have does can did please
tell about give show explain describe details customer this their his her from with your you our
any there document documents loan loans application kyc statement bank letter sanction other
file files rack read say says narrative passage information policy""".split()
)


def _words(text):
    return [
        w for w in re.findall("[a-z]+", text.lower()) if len(w) >= 3 and w not in _STOP
    ]


def _features(words):
    return {_ALIASES.get(w, w) for w in words}


def _embed(words):
    vector = [0.0] * 768
    for word, count in Counter(_ALIASES.get(w, w) for w in words).items():
        digest = hashlib.blake2s(word.encode(), digest_size=4).digest()
        vector[int.from_bytes(digest, "big") % len(vector)] += math.sqrt(count)
    return vector


def _index(doc):
    """Each reviewed page-local passage is an indivisible citation chunk."""
    for_index = []
    for p in doc.get("passages", []):
        value, field, page = p["value"], p["field_name"], p["page"]
        if (
            p.get("status", "accepted") != "accepted"
            or not 1 <= page <= doc.get("page_count", page)
            or len(value) > 1200
            or re.search(r"[\d@]", value)
        ):
            continue
        words = _words(value)
        if words:
            evidence = dict(
                document_id=doc["document_id"], page=page, field_name=field, value=value
            )
            for_index.append((evidence, _embed(words)))
    return for_index


def search_documents(user, loan_id, query):
    """Fuse exact token and vector rankings. Refuse zero concept overlap."""
    words = _words(query)
    if not words or not loan_id or user.get("role") != "analyst":
        return []
    candidates = []
    with _session(user) as conn:
        for _, passages in _read(conn, loan_id=loan_id, accepted=True):
            for evidence, vector in passages:
                tokens = _words(evidence["value"])
                if _features(words) & _features(tokens):
                    lexical = len(set(words) & set(tokens)) / len(set(words))
                    candidates.append((evidence, vector, lexical))
        if not candidates:
            return []
        vectors = [json.dumps(c[1]) for c in candidates]
        rows = conn.execute(
            """
            SELECT ord-1, 1 - (v::vector <=> %s::vector) AS similarity
            FROM unnest(%s::text[]) WITH ORDINALITY AS items(v,ord)
            ORDER BY similarity DESC, ord
        """,
            (json.dumps(_embed(words)), vectors),
        ).fetchall()
    scores = Counter()
    for rank, (index, _) in enumerate(rows, 1):
        scores[index] += 1 / (60 + rank)
    for rank, index in enumerate(sorted(scores, key=lambda i: -candidates[i][2]), 1):
        if candidates[index][2]:
            scores[index] += 1 / (60 + rank)
    return [candidates[i][0] for i, _ in scores.most_common(5)]


def permitted(user, loan):
    with _session(user) as conn:
        return conn.execute(
            "SELECT sandbox.in_scope(%s,%s)", (user["branch"], loan)
        ).fetchone()[0]


def receipts(user):
    if user.get("role") != "auditor" or "audit" not in user.get("permissions", []):
        raise PermissionError("Audit access denied")
    with _session(user) as db:
        return {
            key.hex: dict(revision=revision, committed_at=when.isoformat())
            for key, revision, when in db.execute(
                "SELECT event_id,revision,committed_at FROM sandbox.commit_receipt"
            )
        }
