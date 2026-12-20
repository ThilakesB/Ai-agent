"""Operator-only lifecycle for the synthetic sandbox. Run offline."""

import argparse
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import psycopg

import auth
import ingestion
import rack


def directory():
    return Path(os.getenv("RACK_DIR", ".local"))


def staging(key):
    return directory() / "quarantine" / key


def stage(doc, blob):
    path = staging(doc["document_id"])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    nonce = os.urandom(12)
    payload = nonce + rack._cipher().encrypt(nonce, blob, path.name.encode())
    with path.open("xb") as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())


def pending(doc):
    path = staging(doc["document_id"])
    data = path.read_bytes()
    return rack._cipher().decrypt(data[:12], data[12:], path.name.encode())


def stored(state=None):
    # The operator process uses the migration identity. Restrict the result
    # to lifecycle metadata and never send it through an HTTP route.
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        with db.cursor(name="lifecycle") as cursor:
            cursor.execute(
                """SELECT document_id,branch,loan_id,customer_id,revision,status,payload
                FROM sandbox.document WHERE (%s::text IS NULL OR status=%s)""",
                (state, state),
            )
            cipher = rack._cipher()
            for *scope, payload in cursor:
                key, branch, loan, _, _, status = scope
                row = dict(document_id=key, branch=branch, loan_id=loan, status=status)
                if payload:
                    import json

                    doc, _ = json.loads(
                        cipher.decrypt(payload[:12], payload[12:], rack._encode(scope))
                    )
                    row.update(
                        retention_until=doc.get("retention_until"),
                        uploaded_by=doc.get("uploaded_by"),
                    )
                yield row


def cleanup(key):
    ingestion.purge(key)
    staging(key).unlink(missing_ok=True)


def withdraw(loan):
    """Operator verifies a request before invoking. Revocation precedes removal."""
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        branch = db.execute(
            """SELECT CASE WHEN loan_id<='L120' THEN '014' ELSE '027' END
                             FROM sandbox.consent WHERE loan_id=%s FOR UPDATE""",
            (loan,),
        ).fetchone()
        if not branch:
            raise ValueError("Unknown synthetic loan")
        actor = dict(id="sandbox-custodian", branch=branch[0])
        auth.audit(actor, "127.0.0.1", "consent", "withdrawn", loan)
        db.execute(
            """UPDATE sandbox.consent SET withdrawn_at=clock_timestamp()
                      WHERE loan_id=%s AND withdrawn_at IS NULL""",
            (loan,),
        )


def hold(loan, authority, reviewer, review_on):
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v) for v in (authority, reviewer)):
        raise ValueError("Use opaque references")
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.execute(
            """INSERT INTO sandbox.hold(loan_id,authority_ref,reviewer_ref,review_on)
        VALUES (%s,%s,%s,%s)""",
            (loan, authority, reviewer, review_on),
        )
        auth.audit(
            dict(id=reviewer, branch="014" if loan <= "L120" else "027"),
            "127.0.0.1",
            "hold",
            "requested",
            loan,
        )


def release(loan):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        if not db.execute(
            """UPDATE sandbox.hold SET released_at=clock_timestamp()
          WHERE loan_id=%s AND released_at IS NULL""",
            (loan,),
        ).rowcount:
            raise ValueError("No active hold")
        auth.audit(
            dict(id="sandbox-custodian", branch="014" if loan <= "L120" else "027"),
            "127.0.0.1",
            "hold",
            "release_requested",
            loan,
        )


def replay():
    """Run offline before exposing a restored synthetic rack.

    The encrypted permission and deletion journal is retained independently
    of PostgreSQL and the originals being restored.
    """
    demo = os.getenv("RACK_DEMO") == "1"
    journal = directory() / ("events.sqlite3" if demo else "oidc-events.sqlite3")
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        existing = db.execute("SELECT EXISTS(SELECT FROM sandbox.document)").fetchone()[
            0
        ]
        if not journal.exists():
            if existing:
                raise RuntimeError(
                    "Restore the retained journal before opening the rack"
                )
            return 0
        deletions = set()
        active_holds = set()
        for branch in ("014", "027"):
            oversight = dict(
                id="restore", role="auditor", permissions=["audit"], branch=branch
            )
            # Read oldest first to preserve the order of hold decisions.
            for event in reversed(auth.events(oversight)):
                action, outcome, key = (
                    event["action"],
                    event["outcome"],
                    event["scope_id"],
                )
                if action == "hold":
                    if outcome == "requested":
                        active_holds.add(key)
                    if outcome == "release_requested":
                        active_holds.discard(key)
                if event["user"] != "sandbox-custodian":
                    continue
                if action == "deletion":
                    deletions.add(key)
                if action == "consent" and outcome == "withdrawn":
                    db.execute(
                        """UPDATE sandbox.consent SET withdrawn_at=COALESCE(withdrawn_at,%s)
                        WHERE loan_id=%s""",
                        (datetime.fromisoformat(event["timestamp"]), key),
                    )
        held = {
            row[0]
            for row in db.execute(
                "SELECT loan_id FROM sandbox.hold WHERE released_at IS NULL"
            )
        }
        if active_holds - held:
            raise RuntimeError("Reconcile retained holds before opening the rack")
    count = sweep(retained=deletions)
    if deletions:
        protected = {row["document_id"] for row in stored() if row["loan_id"] in held}
        for key in deletions - protected:
            cleanup(key)
    return count


def sweep(requested=None, *, retained=frozenset()):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        held = {
            row[0]
            for row in db.execute(
                "SELECT loan_id FROM sandbox.hold WHERE released_at IS NULL"
            )
        }
        withdrawn = {
            row[0]
            for row in db.execute(
                "SELECT loan_id FROM sandbox.consent WHERE withdrawn_at IS NOT NULL"
            )
        }

    count = 0
    for row in stored():
        key = row["document_id"]
        if row["loan_id"] in held:
            if key == requested:
                raise ValueError("Verified hold blocks purge. Re-submit on release.")
            continue
        if row["status"] == "deleted":
            cleanup(key)
            continue
        expired = row["retention_until"] and datetime.fromisoformat(
            row["retention_until"]
        ) <= datetime.now(timezone.utc)
        if (
            not expired
            and requested != key
            and key not in retained
            and row["loan_id"] not in withdrawn
        ):
            continue
        actor = dict(
            id="sandbox-custodian",
            role="custodian",
            branch=row["branch"],
            loans=[row["loan_id"]],
        )
        event = auth.audit(
            actor,
            "127.0.0.1",
            "deletion",
            "withdrawal"
            if row["loan_id"] in withdrawn
            else "expiry"
            if expired
            else "requested",
            key,
        )
        if rack.delete(actor, key, event):
            cleanup(key)
            auth.audit(actor, "127.0.0.1", "deletion", "purged", key)
            count += 1
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--delete", help="Verified synthetic document ID")
    parser.add_argument("--expire", action="store_true")
    parser.add_argument("--withdraw", help="Verified synthetic loan ID")
    parser.add_argument(
        "--hold", nargs=4, metavar=("LOAN", "AUTHORITY", "REVIEWER", "REVIEW_DATE")
    )
    parser.add_argument("--release")
    args = parser.parse_args()
    if (
        sum(
            map(
                bool, (args.delete, args.expire, args.withdraw, args.hold, args.release)
            )
        )
        != 1
    ):
        parser.error("Choose one lifecycle action")
    from app import setup_db

    setup_db()
    if args.hold:
        hold(*args.hold)
    if args.release:
        release(args.release)
    if args.withdraw:
        withdraw(args.withdraw)
    print(f"Purged {sweep(args.delete)} document(s)")
