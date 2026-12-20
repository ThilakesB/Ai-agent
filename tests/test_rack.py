import os
from pathlib import Path
import tempfile
from uuid import uuid4

import psycopg
import pytest
from cryptography.exceptions import InvalidTag

import rack


@pytest.fixture(scope="module", autouse=True)
def sandbox(tmp_path_factory):
    directory = tmp_path_factory.mktemp("private-rack")
    # platformdirs checks ancestor ownership. Use a private path in the workspace.
    with (
        tempfile.TemporaryDirectory(dir=Path.cwd()) as runtime,
        pytest.MonkeyPatch.context() as env,
    ):
        env.setenv("XDG_RUNTIME_DIR", runtime)
        import pgserver

        server = pgserver.get_server(directory / "pg", cleanup_mode="delete")
        try:
            env.setenv("DATABASE_URL", server.get_uri())
            env.setenv("RACK_DIR", str(directory))
            env.setenv("RACK_DEMO", "1")
            rack.init()
            rack.init()
            yield
        finally:
            server.cleanup()


OFFICER = dict(id="u1", role="officer", loans=["L001"], branch="014")
ANALYST = dict(OFFICER, id="u2", role="analyst")
CUSTODIAN = dict(OFFICER, id="u3", role="custodian")
NOTE = dict(
    page=1, field_name="clause", value="Early repayment is permitted without penalty."
)


def new(**changes):
    doc = dict(
        document_id=str(uuid4()),
        branch="014",
        loan_id="L001",
        customer_id="C001",
        fields=[],
        doc_type="loan_application",
        status="accepted",
        passages=[NOTE],
    )
    return {**doc, **changes}


def test_scope_and_roles():
    doc = new()
    rack.save(OFFICER, doc)
    assert doc in rack.documents(ANALYST)
    assert rack.get(ANALYST, doc["document_id"]) == doc
    for mismatch in (
        dict(branch="027"),
        dict(loans=["L002"]),
        dict(id=""),
        dict(role="admin"),
        dict(loans="L001"),
        dict(loans=[]),
    ):
        user = dict(ANALYST, **mismatch)
        assert rack.get(user, doc["document_id"]) is None
        assert rack.documents(user) == []
        assert rack.search_documents(user, "L001", "EMI") == []
    with pytest.raises(PermissionError):
        rack.save(dict(OFFICER, loans=[]), new())
    with pytest.raises(PermissionError):
        rack.save(dict(OFFICER, role="auditor"), doc)
    with pytest.raises(PermissionError):
        rack.delete(ANALYST, doc["document_id"])
    with pytest.raises(psycopg.errors.CheckViolation):
        rack.save(OFFICER, new(customer_id="C002"))


def test_revision_and_purge():
    doc = new(status="processing")
    rack.save(OFFICER, doc)
    doc["status"] = "pending"
    rack.save(OFFICER, doc)
    with pytest.raises(rack.Conflict):
        rack.save(OFFICER, doc)
    stale = doc.copy()
    doc["status"] = "accepted"
    rack.save(ANALYST, doc)
    with pytest.raises(rack.Conflict):
        rack.save(ANALYST, stale)
    key = (doc["document_id"],)
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        history = "SELECT count(*) FROM sandbox.history WHERE document_id=%s"
        assert conn.execute(history, key).fetchone()[0] == 2
        assert rack.delete(CUSTODIAN, *key)
        assert not rack.delete(CUSTODIAN, *key)
        assert conn.execute(history, key).fetchone()[0] == 0
        assert rack.get(OFFICER, *key) is None
    with pytest.raises(rack.Conflict):
        rack.save(ANALYST, doc)
    with pytest.raises(rack.Conflict):
        rack.save(OFFICER, new(document_id=doc["document_id"]))


def test_search():
    officer = dict(OFFICER, loans=["L002"])
    analyst = dict(ANALYST, loans=["L002"])
    doc = new(loan_id="L002", customer_id="C002", status="pending")
    rack.save(officer, doc)

    def hits(question):
        return rack.search_documents(analyst, "L002", question)

    assert hits("EMI") == []
    doc.update(
        status="accepted",
        passages=[
            NOTE,
            dict(NOTE, status="pending"),
            dict(NOTE, value="EMI via user@example"),
            dict(NOTE, value="EMI amount 9999"),
        ],
    )
    rack.save(analyst, doc)
    assert hits("Tell me about the EMI") == [dict(NOTE, document_id=doc["document_id"])]
    assert hits("Collateral details") == []
    assert hits("What does the loan document say?") == []
    doc["passages"] = []
    rack.save(analyst, doc)
    assert hits("repayment") == []


def test_cipher_binding_and_missing_context():
    doc = new()
    rack.save(OFFICER, doc)
    key = (doc["document_id"],)
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("SET LOCAL ROLE rack_sandbox_runtime")
        assert not conn.execute("SELECT FROM sandbox.document").fetchall()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        payload = conn.execute(
            "SELECT payload FROM sandbox.document WHERE document_id=%s", key
        ).fetchone()[0]
        assert NOTE["value"].encode() not in payload
        conn.execute(
            "UPDATE sandbox.document SET revision=revision+1 WHERE document_id=%s", key
        )
    with pytest.raises(InvalidTag):
        rack.get(OFFICER, *key)
    rack.delete(CUSTODIAN, *key)


def test_self_review_expiry_withdrawal():
    officer = dict(OFFICER, loans=["L003"])
    analyst = dict(ANALYST, loans=["L003"])
    for change in (
        dict(consent="withdrawn"),
        dict(purpose="marketing"),
        dict(retention_until="2025-01-01T00:00:00+00:00"),
    ):
        doc = new(loan_id="L003", customer_id="C003", **change)
        rack.save(officer, doc)
        assert rack.get(analyst, doc["document_id"]) is None
        assert rack.search_documents(analyst, "L003", "EMI") == []
    doc = new(loan_id="L003", customer_id="C003")
    rack.save(officer, doc)
    with pytest.raises(rack.Conflict):
        rack.save(dict(analyst, id=officer["id"]), doc)


def test_staged_recovery_and_erasure(monkeypatch):
    import auth
    import ingestion
    import lifecycle
    import synthetic

    monkeypatch.setenv("RACK_DEMO", "1")
    import app

    user = auth._demo("officer")
    lifecycle.sweep()  # Clear unrelated expired fixtures before measuring this request.
    blob = synthetic.render("loan_application", synthetic.values(1, "loan_application"))
    d = app.document(user, "L001", blob)
    key = d["document_id"]
    lifecycle.stage(d, blob)
    assert blob not in lifecycle.staging(key).read_bytes()
    rack.save(user, d)
    app.recover()
    assert rack.get(user, key)["status"] == "accepted"
    assert ingestion.read_original(key) == blob
    assert not lifecycle.staging(key).exists()
    assert lifecycle.sweep(key) == 1
    assert rack.get(user, key) is None
    assert not ingestion._object(key).exists()
    assert lifecycle.sweep(key) == 0


def test_withdrawal_blocks_all_operations_before_sweep():
    import lifecycle

    actor = dict(OFFICER, loans=["L002"])
    doc = new(loan_id="L002", customer_id="C002")
    rack.save(actor, doc)
    assert rack.permitted(actor, "L002")
    lifecycle.withdraw("L002")
    rack.init()
    assert not rack.permitted(actor, "L002")
    assert rack.get(actor, doc["document_id"]) is None
    with pytest.raises(PermissionError):
        rack.save(actor, new(loan_id="L002", customer_id="C002"))
    lifecycle.sweep()
    assert any(
        row["document_id"] == doc["document_id"] for row in lifecycle.stored("deleted")
    )


def test_atomic_mutation_receipt_and_rollback():
    doc = new()
    auditor = dict(OFFICER, role="auditor", permissions=["audit"])
    committed = uuid4().hex
    rack.save(OFFICER, doc, committed)
    assert rack.receipts(auditor)[committed]["revision"] == 1
    failed = uuid4().hex
    with pytest.raises(rack.Conflict):
        rack.save(ANALYST, dict(doc, revision=999), failed)
    assert failed not in rack.receipts(auditor)
    assert committed not in rack.receipts(dict(auditor, branch="027"))
    with pytest.raises(PermissionError):
        rack.receipts(ANALYST)


def test_hold_protects_source_and_blocks_processing():
    import lifecycle

    actor = dict(OFFICER, loans=["L003"])
    doc = new(loan_id="L003", customer_id="C003")
    rack.save(actor, doc)
    key = doc["document_id"]
    lifecycle.hold("L003", "policy-test", "reviewer-test", "2030-01-01")
    assert not rack.permitted(actor, "L003")
    assert rack.get(actor, key) is None
    assert not rack.delete(dict(CUSTODIAN, loans=["L003"]), key)
    with pytest.raises(ValueError, match="hold"):
        lifecycle.sweep(key)
    lifecycle.release("L003")
    assert rack.get(actor, key) == doc
    lifecycle.sweep(key)


def test_restore_replays_deletion_before_serving(monkeypatch):
    """Round-trip a PostgreSQL data snapshot and the encrypted source file."""
    from pathlib import Path
    import subprocess
    from urllib.parse import urlsplit, urlunsplit
    import pgserver
    import auth
    import ingestion
    import lifecycle
    import app
    import synthetic

    bin_dir = Path(pgserver.__file__).parent / "pginstall" / "bin"
    officer = auth._demo("officer")
    analyst = auth._demo("analyst")
    blob = synthetic.render("sanction_letter", synthetic.values(1, "sanction_letter"))
    d = app.document(officer, "L001", blob)
    key = d["document_id"]
    rack.save(officer, d)
    app.process(officer, "127.0.0.1", d, blob)
    app.approve_passage(analyst, d, 1, synthetic.NOTE, "127.0.0.1")
    assert any(
        h["document_id"] == key
        for h in rack.search_documents(analyst, "L001", "repayment")
    )
    source = ingestion._object(key).read_bytes()
    url = os.environ["DATABASE_URL"]
    # The URL is a local socket without credentials issued by the test server.
    dump = subprocess.check_output([bin_dir / "pg_dump", "--schema=sandbox", url])
    assert lifecycle.sweep(key) == 1
    with psycopg.connect(url, autocommit=True) as db:
        db.execute("CREATE DATABASE recovery")
    restored = urlunsplit(urlsplit(url)._replace(path="/recovery"))
    monkeypatch.setenv("DATABASE_URL", restored)
    with psycopg.connect(restored) as db:
        db.execute("CREATE EXTENSION vector")
    subprocess.run(
        [bin_dir / "psql", "-X", "-v", "ON_ERROR_STOP=1", "--quiet", restored],
        input=dump,
        check=True,
    )
    rack.init()
    ingestion._object(key).write_bytes(source)
    # Offline validation only. No application listener connects before replay.
    assert rack.get(analyst, key) and ingestion.read_original(key) == blob
    assert lifecycle.replay() >= 1
    assert rack.get(analyst, key) is None
    assert not ingestion._object(key).exists()
    assert not any(
        h["document_id"] == key
        for h in rack.search_documents(analyst, "L001", "repayment")
    )
    assert lifecycle.replay() == 0
    journal = lifecycle.directory() / "events.sqlite3"
    retained = journal.with_suffix(".offline")
    journal.rename(retained)
    try:
        with pytest.raises(RuntimeError, match="retained journal"):
            lifecycle.replay()
    finally:
        retained.rename(journal)
