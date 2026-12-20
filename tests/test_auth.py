from urllib.parse import parse_qs, urlsplit
import json
import sqlite3
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import auth


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("RACK_DEMO", "1")
    monkeypatch.setenv("RACK_DIR", str(tmp_path))
    app = FastAPI()
    auth.install(app)
    with TestClient(app) as client:
        yield client


def test_masks():
    for field in ("UPI ID", "Account Number", "pan", "aadhaar", "pan_masked"):
        assert auth.mask(field, "faux@demo") == "****demo"
        assert auth.mask(field, "1234") == "****"
    assert auth.mask("full_name", "Example") == "Example"


def test_demo_sessions(client):
    assert client.get("/api/me").json()["role"] == "analyst"
    assert client.post("/api/demo/admin", headers={"Origin": "https://other.invalid"}).status_code == 403
    assert client.get("/api/admin").status_code == 403
    assert client.post("/api/demo/admin").json()["loans"] == []
    assert client.get("/api/me").json()["permissions"] == ["admin"]
    proposal = {"kind": "role", "target": "demo-admin", "value": "analyst"}
    assert client.post("/api/admin", json=proposal).status_code == 403
    proposal["target"] = "demo-officer"
    assert client.post("/api/admin", json=proposal).json()["status"] == "pending"
    assert client.get("/api/admin").json()["proposals"][0]["version"] == 1
    assert client.post("/api/demo/officer").json()["role"] == "officer"
    assert client.post("/api/admin", json=proposal).status_code == 403
    assert client.get("/api/me").headers["cache-control"] == "no-store"


def test_audit(client, tmp_path):
    officer = client.post("/api/demo/officer").json()
    auditor = client.post("/api/demo/auditor").json()
    with pytest.raises(HTTPException):
        auth.events(officer)
    auth.audit(officer, "127.0.0.1", "upload", "ok", "synthetic-doc")
    auth.audit({**officer, "branch": "027"}, "127.0.0.1", "view", "ok")
    events = auth.events(auditor)
    assert all(event["branch"] == "014" for event in events)
    assert events[0]["scope_id"] == "synthetic-doc"
    path = tmp_path / "events.sqlite3"
    assert b"synthetic-doc" not in path.read_bytes()
    with sqlite3.connect(path) as db:
        for statement in ("DELETE FROM events", "UPDATE events SET payload=NULL"):
            with pytest.raises(sqlite3.IntegrityError, match="append only"):
                db.execute(statement)
    (tmp_path / "audit.key").unlink()
    assert client.post("/api/demo/analyst").status_code == 503


@pytest.mark.parametrize("mode", ["valid", "bad_aud", "expired", "bad_nonce", "bad_iss"])
def test_oidc(monkeypatch, tmp_path, mode):
    """Exercise the full Authlib redirect and signature validation without an external IdP."""
    origin, issuer = "https://rack.invalid", "https://id.invalid"
    grants = tmp_path / "grants.json"
    key = tmp_path / "key"
    key.write_bytes(auth.secrets.token_bytes(32))
    key.chmod(0o600)
    grants.write_text(json.dumps({"subject": {"id": "actor1", "role": "analyst", "loans": ["L002"],
                                              "branch": "014", "expires_at": time.time() + 600}}))
    for name, value in {"DEMO": "0", "DIR": tmp_path, "GRANTS_FILE": grants, "AUDIT_KEY_FILE": key,
                        "PUBLIC_URL": origin, "OIDC_ISSUER": issuer, "OIDC_CLIENT_ID": "rack",
                        "OIDC_CLIENT_SECRET": auth.secrets.token_hex()}.items():
        monkeypatch.setenv("RACK_" + name, str(value))
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    jwk["kid"] = "test"
    metadata = dict(issuer=issuer, jwks_uri=issuer + "/keys", authorization_endpoint=issuer + "/auth",
                    token_endpoint=issuer + "/exchange")

    async def send(self, request, **kwargs):
        if request.url.path == "/.well-known/openid-configuration":
            data = metadata
        elif request.url.path == "/keys":
            data = {"keys": [jwk]}
        else:
            assert request.url.path == "/exchange" and b"code_verifier=" in request.content
            now = int(time.time())
            claims = dict(iss=issuer, sub="subject", aud="rack", exp=now + 120, iat=now, nonce=nonce)
            claims.update({"bad_aud": {"aud": "wrong"}, "bad_iss": {"iss": origin},
                           "expired": {"exp": now - 10}, "bad_nonce": {"nonce": "bad"}}.get(mode, {}))
            token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test"})
            data = dict(id_token=token, access_token="synthetic", token_type="Bearer")
        return httpx.Response(200, json=data, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    app = FastAPI()
    auth.install(app)
    with TestClient(app, base_url=origin, follow_redirects=False) as client:
        assert client.get("/api/me").status_code == 401
        assert client.post("/api/demo/admin", headers={"origin": origin}).status_code == 404
        login = client.get("/login")
        params = parse_qs(urlsplit(login.headers["location"]).query)
        assert params["code_challenge_method"] == ["S256"]
        nonce = params["nonce"][0]
        callback = "/auth/callback?code=test&state=" + params["state"][0]
        result = client.get(callback)
        if mode == "valid":
            assert result.status_code == 303
            user = client.get("/api/me").json()
            assert user["loans"] == ["L002"] and "reveal" not in user["permissions"]
            grants.write_text("{}")
            assert client.get("/api/me").status_code == 403
        else:
            assert result.status_code == 401
            assert client.get("/api/me").status_code == 401
        assert client.get(callback).status_code == 401


def test_suspension_is_branch_scoped(monkeypatch, tmp_path):
    grants_path = tmp_path / "grants.json"
    key = tmp_path / "key"
    key.write_bytes(auth.secrets.token_bytes(32))
    key.chmod(0o600)
    monkeypatch.setenv("RACK_DIR", str(tmp_path))
    monkeypatch.setenv("RACK_DEMO", "0")
    monkeypatch.setenv("RACK_AUDIT_KEY_FILE", str(key))
    monkeypatch.setenv("RACK_GRANTS_FILE", str(grants_path))
    grants_path.write_text(json.dumps({"subject": {"id": "worker", "role": "officer", "loans": ["L001"],
                                                   "branch": "014", "expires_at": time.time() + 600}}))
    admin = {"id": "admin", "branch": "027", "role": "admin", "demo": False}
    assert not auth._settings(admin)["users"]
    admin["branch"] = "014"
    assert auth._grant("subject")["id"] == "worker"
    auth._proposals(admin, auth.Change(kind="suspend", target="worker", value="disabled"))
    with pytest.raises(HTTPException) as exc:
        auth._grant("subject")
    assert exc.value.status_code == 403
