"""Synthetic Rack identity, authorization, identifier projection and audit (ADR AUTH)."""
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from authlib.integrations.starlette_client import OAuth
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

ROLES = {
    "officer": ("view", "upload"),
    "analyst": ("view", "query", "inventory", "review", "reveal", "original", "export"),
    "auditor": ("view", "audit"),
    "admin": ("admin",),
}
EXPLICIT = {"inventory", "export", "original", "reveal"}
SENSITIVE = {"aadhaar", "aadhar", "aadhaarnumber", "aadhaarmasked", "pan", "pannumber",
             "panmasked", "accountnumber", "accountno", "upiid", "upi", "vpa"}
_trace = ContextVar("trace", default=None)
_audit_lock = threading.Lock()


def mask(field_name, value):
    name = re.sub("[^a-z0-9]", "", field_name.lower())
    if name not in SENSITIVE or value is None:
        return value
    text = str(value).strip()
    return "****" + (text[-4:] if len(text) > 4 else "")


def _demo(role):
    if role not in ROLES:
        raise HTTPException(404, "Unknown role")
    return dict(id="demo-" + role, branch="014", role=role, demo=True,
                loans=[] if role == "admin" else ["L001", "L002", "L003"],
                permissions=list(ROLES[role]))


def _grant(sub):
    """Re-evaluate trusted operator-managed grants on every request."""
    try:
        grant = json.loads(Path(os.environ["RACK_GRANTS_FILE"]).read_text())[sub]
        role = grant["role"]
        actor, branch, loans = grant["id"], grant["branch"], grant["loans"]
        if not (isinstance(loans, list) and all(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", item)
                                                for item in [actor, branch, *loans])):
            raise ValueError
        explicit = grant.get("allow", [])
        if not isinstance(explicit, list) or not grant["expires_at"] > time.time() or _disabled(actor, branch):
            raise ValueError
        return dict(id=actor, role=role, branch=branch, demo=False,
                    loans=[] if role == "admin" else loans,
                    permissions=[p for p in ROLES[role] if p not in EXPLICIT or p in explicit])
    except (OSError, KeyError, TypeError, ValueError):
        raise HTTPException(403, "No active grant") from None


def _ledger():
    root = Path(os.getenv("RACK_DIR", ".local"))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / ("events.sqlite3" if os.getenv("RACK_DEMO") == "1" else "oidc-events.sqlite3")
    if os.getenv("RACK_DEMO") == "1":
        key = root / "audit.key"
        if not path.exists() and not key.exists():
            with os.fdopen(os.open(key, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb") as f:
                f.write(AESGCM.generate_key(bit_length=256))
                f.flush()
                os.fsync(f.fileno())
    else:
        key = Path(os.environ["RACK_AUDIT_KEY_FILE"])
    if key.stat().st_mode & 0o077:
        raise PermissionError("Insecure audit key permissions")
    raw = key.read_bytes()
    if len(raw) != 32:
        raise ValueError("Invalid audit key")
    return path, AESGCM(raw)


def audit(user, ip, action, outcome, scope_id=None):
    """Only pass machine action/outcome codes and server-issued scope IDs here."""
    event = dict(event_id=uuid4().hex, timestamp=datetime.now(timezone.utc).isoformat(),
                 trace_id=_trace.get() or uuid4().hex, user=user["id"], branch=user["branch"],
                 ip=ip, action=action, outcome=outcome, scope_id=scope_id,
                 purpose="synthetic_review")
    try:
        with _audit_lock:
            path, cipher = _ledger()
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("""
                    PRAGMA synchronous=FULL;
                    CREATE TABLE IF NOT EXISTS events(n INTEGER PRIMARY KEY, payload BLOB NOT NULL);
                    CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON events
                        BEGIN SELECT RAISE(ABORT,'append only'); END;
                    CREATE TRIGGER IF NOT EXISTS no_update BEFORE UPDATE ON events
                        BEGIN SELECT RAISE(ABORT,'append only'); END;
                    BEGIN IMMEDIATE;
                """)
                n = db.execute("SELECT COALESCE(max(n),0)+1 FROM events").fetchone()[0]
                nonce = os.urandom(12)
                payload = cipher.encrypt(nonce, json.dumps(event).encode(), n.to_bytes(8))
                db.execute("INSERT INTO events VALUES(?,?)", (n, nonce + payload))
        return event["event_id"]
    except Exception:
        raise HTTPException(503, "Audit unavailable") from None


def events(user):
    if user["role"] != "auditor" or "audit" not in user["permissions"]:
        raise HTTPException(403, "Audit access denied")
    try:
        with _audit_lock:
            path, cipher = _ledger()
            output = []
            with closing(sqlite3.connect(path, isolation_level=None)) as db:
                for n, payload in db.execute("SELECT n,payload FROM events ORDER BY n DESC"):
                    event = json.loads(cipher.decrypt(payload[:12], payload[12:], n.to_bytes(8)))
                    if event["branch"] == user["branch"]:
                        output.append(event)
            return output
    except Exception:
        raise HTTPException(503, "Audit unavailable") from None


def _ip(request):
    return request.client.host if request.client else "unknown"


def current(request: Request):
    state = request.scope["session"]
    if request.app.state.rack_demo:
        return _demo(state.get("role", "analyst"))
    if "sub" not in state:
        raise HTTPException(401, "Sign in required")
    return _grant(state["sub"])


def require(request: Request, permission):
    user = current(request)
    if permission not in user["permissions"]:
        request.state.denied = permission
        raise HTTPException(403, "Permission denied")
    return user


def _https(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname and not parts.username and not parts.fragment


def install(app):
    demo = app.state.rack_demo = os.getenv("RACK_DEMO") == "1"
    origin = os.getenv("RACK_PUBLIC_URL", "").rstrip("/")
    issuer = os.getenv("RACK_OIDC_ISSUER", "")
    client_id = os.getenv("RACK_OIDC_CLIENT_ID")
    client_secret = os.getenv("RACK_OIDC_CLIENT_SECRET")
    oidc = None
    if not demo and client_id and client_secret and _https(origin) and _https(issuer):
        oidc = OAuth().register(
            name="rack", client_id=client_id, client_secret=client_secret,
            server_metadata_url=issuer.rstrip("/") + "/.well-known/openid-configuration",
            client_kwargs={"scope": "openid", "code_challenge_method": "S256"})
    sessions = {}
    cookie = "rack_demo" if demo else "__Host-rack"

    @app.middleware("http")
    async def session(request: Request, call_next):
        # Tokens and PKCE data never go into browser-readable cookies.
        now = time.time()
        for key, (until, _) in list(sessions.items()):
            if until <= now:
                sessions.pop(key, None)
        sid = request.cookies.get(cookie, "")
        _, state = sessions.get(sid, (0, {}))
        request.scope["session"] = state.copy()
        request.state.rotate = False
        request.state.until = now + 900
        request.state.trace_id = uuid4().hex
        _trace.set(request.state.trace_id)
        def log_denial(action, outcome):
            try:
                user = current(request)
            except HTTPException:
                user = {"id": "anonymous", "branch": ""}
            audit(user, _ip(request), action, outcome)

        expected = str(request.base_url).rstrip("/") if demo else origin
        unsafe = request.method not in ("GET", "HEAD", "OPTIONS")
        if unsafe and (request.headers.get("origin", expected if demo else "") != expected
                       or request.headers.get("sec-fetch-site") in ("cross-site", "same-site")):
            try:
                log_denial("origin", "denied")
            except HTTPException:
                return JSONResponse({"detail": "Audit unavailable"}, 503)
            return JSONResponse({"detail": "Invalid origin"}, 403)
        # Consume login state once, even if the exchange fails.
        if request.url.path == "/auth/callback":
            sessions.pop(sid, None)
        response = await call_next(request)
        if request.url.path.startswith("/api/") and 400 <= response.status_code < 500:
            route = getattr(request.scope.get("route"), "name", "request")
            try:
                log_denial(getattr(request.state, "denied", route), "denied")
            except HTTPException:
                return JSONResponse({"detail": "Audit unavailable"}, 503)
        if request.state.rotate:
            sessions.pop(sid, None)
            if not request.session:
                response.delete_cookie(cookie, secure=not demo, httponly=True)
            elif len(sessions) >= 4096:
                return JSONResponse({"detail": "Session capacity reached"}, 503)
            else:
                new_id = secrets.token_urlsafe(32)
                sessions[new_id] = (request.state.until, request.session.copy())
                response.set_cookie(cookie, new_id, secure=not demo, httponly=True,
                                    samesite="lax", max_age=int(request.state.until - now))
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                                 "X-Trace-Id": request.state.trace_id})
        return response

    @app.get("/api/admin")
    def admin(request: Request):
        user = require(request, "admin")
        audit(user, _ip(request), "policy_view", "ok")
        return _settings(user)

    @app.post("/api/admin")
    def propose(request: Request, change: Change):
        user = require(request, "admin")
        if change.target == user["id"]:
            request.state.denied = "self_grant"
            raise HTTPException(403, "Cannot modify own grants")
        if change.kind in {"role", "suspend"}:
            users = _settings(user)["users"]
            if not any(u["id"] == change.target for u in users):
                raise HTTPException(404, "Unknown actor")
        if not change.valid():
            raise HTTPException(422, "Invalid proposal")
        audit(user, _ip(request), "policy_submit", "attempt")
        proposal = _proposals(user, change)
        audit(user, _ip(request), "policy_submit", "ok", str(proposal["version"]))
        return proposal

    @app.get("/api/me")
    async def me(request: Request):
        return current(request)

    if demo:
        @app.post("/api/demo/{role}")
        async def switch(request: Request, role: str):
            user = _demo(role)
            audit(user, _ip(request), "demo_session", "ok")
            request.session.clear()
            request.session["role"] = role
            request.state.rotate = True
            return user

    @app.get("/login")
    async def login(request: Request):
        if not oidc:
            raise HTTPException(503, "OIDC is not configured")
        request.session.clear()
        try:
            metadata = await oidc.load_server_metadata()
            if metadata["issuer"] != issuer or not all(_https(metadata[k]) for k in
                    ("authorization_endpoint", "token_endpoint", "jwks_uri")):
                raise ValueError
            metadata["id_token_signing_alg_values_supported"] = ["RS256", "ES256", "PS256"]
            response = await oidc.authorize_redirect(request, origin + "/auth/callback")
            request.state.until = time.time() + 300
            request.state.rotate = True
            return response
        except Exception:
            raise HTTPException(503, "Identity provider unavailable") from None

    @app.get("/auth/callback")
    async def callback(request: Request):
        if not oidc:
            raise HTTPException(503, "OIDC is not configured")
        try:
            token = await oidc.authorize_access_token(request, leeway=0)
            if not token.get("id_token"):
                raise ValueError
            claims = token["userinfo"]
            aud = claims["aud"]
            if (claims["iss"] != issuer or not claims["sub"]
                    or client_id not in (aud if isinstance(aud, list) else [aud])
                    or claims["exp"] <= time.time()):
                raise ValueError
            user = _grant(claims["sub"])
        except Exception:
            audit({"id": "anonymous", "branch": ""}, _ip(request), "login", "denied")
            raise HTTPException(401, "Sign in failed") from None
        audit(user, _ip(request), "login", "ok")
        request.session.clear()
        request.session["sub"] = claims["sub"]
        request.state.until = min(claims["exp"], request.state.until)
        request.state.rotate = True
        return RedirectResponse("/", status_code=303)

    @app.post("/logout")
    async def logout(request: Request):
        request.session.clear()
        request.state.rotate = True
        return {"ok": True}


class Change(BaseModel):
    kind: str
    target: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    value: str = Field(max_length=512)

    def valid(self):
        if self.kind == "role":
            return self.value in ROLES
        if self.kind == "suspend":
            return self.value == "disabled"
        if self.kind == "retention":
            return self.value.isdecimal() and 1 <= int(self.value) <= 36500
        if self.kind == "document_type":
            return all(re.fullmatch("[a-z][a-z0-9_]{0,63}", field.strip())
                       for field in self.value.split(","))
        return False


def _proposals(user, change=None):
    """An append-only change register. External administrators approve increases."""
    with _audit_lock:
        path, cipher = _ledger()
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS proposals(version INTEGER PRIMARY KEY, payload BLOB NOT NULL);
                BEGIN IMMEDIATE;
            """)
            if change:
                version = db.execute("SELECT COALESCE(max(version),0)+1 FROM proposals").fetchone()[0]
                row = dict(**change.model_dump(), proposed_by=user["id"], branch=user["branch"],
                           version=version, demo=user["demo"],
                           status="active" if change.kind == "suspend" and not user["demo"] else "pending")
                nonce = os.urandom(12)
                data = cipher.encrypt(nonce, json.dumps(row).encode(), f"proposal-{version}".encode())
                db.execute("INSERT INTO proposals VALUES(?,?)", (version, nonce + data))
                return row
            rows = []
            for version, data in db.execute("SELECT version,payload FROM proposals ORDER BY version DESC"):
                row = json.loads(cipher.decrypt(data[:12], data[12:], f"proposal-{version}".encode()))
                if row["demo"] == user["demo"] and row["branch"] == user["branch"]:
                    rows.append(row)
            return rows


def _disabled(actor, branch):
    if os.getenv("RACK_DEMO") == "1":
        return False
    # Denials survive session refresh. Re-enablement requires an external decision.
    return any(p["target"] == actor and p["status"] == "active"
               for p in _proposals({"branch": branch, "demo": False}))


def _settings(user):
    if user["demo"]:
        grants = [_demo(role) for role in ROLES]
    else:
        grants = json.loads(Path(os.environ["RACK_GRANTS_FILE"]).read_text()).values()
    proposals = _proposals(user)
    disabled = {p["target"] for p in proposals if p["status"] == "active"}
    users = [dict(id=g["id"], branch=g["branch"], loans=g["loans"], role=g["role"],
                  disabled=g["id"] in disabled) for g in grants if g["branch"] == user["branch"]]
    return dict(users=users, proposals=proposals)
