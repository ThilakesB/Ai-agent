"""Single-process synthetic Rack API. Never connect to a customer data source."""

import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

import auth
import extraction
import ingestion
import lifecycle
import query
import rack
import synthetic


class StepFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(
            {
                "event": "agent_step",
                "timestamp": record.created,
                "trace_id": record.trace_id,
                "step": record.step,
            }
        )


if not query.LOG.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(StepFormatter())
    query.LOG.addHandler(handler)
    query.LOG.setLevel(logging.INFO)


ROOT = Path(__file__).parent
lock = threading.RLock()
REQUIRED = ("kyc", "loan_application", "bank_statement")


def now():
    return datetime.now(timezone.utc).isoformat()


def setup_db():
    if not os.getenv("DATABASE_URL"):
        if os.getenv("RACK_DEMO") != "1":
            raise RuntimeError("Dedicated synthetic DATABASE_URL required")
        base = Path(os.getenv("RACK_DIR", ".local")).resolve()
        runtime = base / "runtime"
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ["XDG_RUNTIME_DIR"] = str(runtime)
        import pgserver

        app.state.pg = pgserver.get_server(base / "pg")
        os.environ["DATABASE_URL"] = app.state.pg.get_uri()
    rack.init()


@asynccontextmanager
async def lifespan(app):
    setup_db()
    lifecycle.replay()
    if app.state.rack_demo:
        recover()
        if (
            os.getenv("RACK_SEED", "1") == "1"
            and not any(lifecycle.stored())
            and not (lifecycle.directory() / "events.sqlite3").exists()
        ):
            seed()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.middleware("http")
async def bounds(request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        limit = 101_000_000 if request.url.path == "/api/upload" else 16384
        if (
            not size.isdigit()
            or len(size) > 10
            or int(size) > limit
            or "transfer-encoding" in request.headers
        ):
            return JSONResponse({"detail": "Request size rejected"}, 413)
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:"
    )
    return resp


auth.install(app)


@app.get("/")
def home():
    return FileResponse(ROOT / "static/index.html")


def ip(request):
    return request.client.host if request.client else "unknown"


def scope(user, loan):
    if loan not in user["loans"] or not re.fullmatch("L[0-9]{3}", loan):
        raise HTTPException(404, "Case unavailable")


def document(user, loan, blob):
    return dict(
        document_id=str(uuid4()),
        loan_id=loan,
        customer_id="C" + loan[1:],
        branch=user["branch"],
        checksum=hashlib.sha256(blob).hexdigest(),
        uploaded_by=user["id"],
        uploaded_at=now(),
        status="processing",
        fields=[],
        passages=[],
        doc_type="other",
        page_count=0,
        confidence=0,
        purpose="synthetic_review",
        consent="synthetic-v1",
        retention_until=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
    )


def refresh(doc):
    doc["status"] = (
        "pending"
        if doc["classification_status"] == "pending"
        or any(f["status"] == "pending" for f in doc["fields"])
        else "accepted"
    )


def process(user, addr, doc, blob, fixture=False):
    key = doc["document_id"]
    try:
        pages = ingestion.process(blob, key)
        for page in pages:
            for line in page["lines"]:
                ref = re.fullmatch(
                    r"(?i)\s*loan[ _]+(?:id|reference|number)\s*:\s*(.+)", line["text"]
                )
                if ref and ref[1].strip() != doc["loan_id"]:
                    raise ingestion.IngestionError("case_mismatch")
        doc.update(extraction.extract(pages), page_count=len(pages), pages=pages)
        doc["classification_status"] = (
            "accepted" if doc["confidence"] >= 0.85 else "pending"
        )
        for f in doc["fields"]:
            if f["field_name"] == "loan_id" and f["value"] != doc["loan_id"]:
                raise ingestion.IngestionError("case_mismatch")
            if not valid_field(f["field_name"], f["value"]):
                f["status"] = "pending"
            if (
                fixture
                and doc["doc_type"] == "loan_application"
                and f["field_name"] in ("address", "upi_id")
            ):
                f.update(
                    status="pending",
                    confidence=0.71 if f["field_name"] == "upi_id" else 0.82,
                )
        refresh(doc)
        event = auth.audit(user, addr, "extraction", "attempt:processed", key)
    except Exception:
        ingestion.purge(key)
        doc.update(status="failed", fields=[], pages=[], passages=[])
        event = auth.audit(user, addr, "extraction", "attempt:failed", key)
        if fixture:
            raise
    with lock:
        rack.save(user, doc, event)
        lifecycle.staging(key).unlink(missing_ok=True)


def recover():
    for row in lifecycle.stored("processing"):
        user = auth._demo("officer")
        if row["uploaded_by"] != user["id"] or row["loan_id"] not in user["loans"]:
            continue
        d = rack.get(user, row["document_id"])
        if not d:
            continue
        try:
            blob = lifecycle.pending(d)
        except FileNotFoundError:
            d["status"] = "failed"
            event = auth.audit(
                user,
                "127.0.0.1",
                "extraction",
                "attempt:interrupted",
                row["document_id"],
            )
            rack.save(user, d, event)
            continue
        if hashlib.sha256(blob).hexdigest() != d["checksum"]:
            raise RuntimeError("Invalid staged file")
        process(user, "127.0.0.1", d, blob)


def seed():
    officer = auth._demo("officer")
    analyst = auth._demo("analyst")
    existing = {(d["loan_id"], d.get("checksum")) for d in rack.documents(officer)}
    for i, loan in enumerate(officer["loans"], 1):
        for kind in ["loan_application", "kyc", "sanction_letter"] + (
            ["bank_statement"] if i == 1 else []
        ):
            blob = synthetic.render(kind, synthetic.values(i, kind, demo=True))
            doc = document(officer, loan, blob)
            if (loan, doc["checksum"]) in existing:
                continue
            key = doc["document_id"]
            event = auth.audit(officer, "127.0.0.1", "upload", "attempt:seed", key)
            rack.save(officer, doc, event)
            process(officer, "127.0.0.1", doc, blob, True)
            if kind == "sanction_letter":
                approve_passage(analyst, doc, 1, synthetic.NOTE, "127.0.0.1")


def enqueue(user, addr, loan, blob):
    doc = document(user, loan, blob)
    with lock:
        for old in rack.documents(user, loan):
            if old["status"] != "failed" and old["checksum"] == doc["checksum"]:
                auth.audit(user, addr, "upload", "duplicate", old["document_id"])
                return dict(status="duplicate", document_id=old["document_id"])
        key = doc["document_id"]
        event = auth.audit(user, addr, "upload", "attempt:queued", key)
        lifecycle.stage(doc, blob)
        try:
            rack.save(user, doc, event)
        except Exception:
            lifecycle.staging(key).unlink(missing_ok=True)
            raise
        try:
            ingestion.submit(process, user, addr, doc, blob)
        except ingestion.IngestionError:
            doc["status"] = "failed"
            event = auth.audit(user, addr, "upload", "attempt:queue_full", key)
            rack.save(user, doc, event)
            lifecycle.staging(key).unlink(missing_ok=True)
            raise
        return dict(status="processing", document_id=key)


@app.post("/api/upload")
async def upload(request: Request):
    user = auth.require(request, "upload")
    results = []
    async with request.form(max_files=20, max_fields=3) as form:
        loan = form.get("loan_id")
        scope(user, loan)
        if not rack.permitted(user, loan):
            raise HTTPException(403, "Case unavailable")
        if form.get("customer_id", "C" + loan[1:]) != "C" + loan[1:]:
            raise HTTPException(422, "Mismatched case")
        for file in form.getlist("files"):
            try:
                if not hasattr(file, "read"):
                    raise ingestion.IngestionError("invalid_file")
                blob = await ingestion.read_upload(file)
                results.append(
                    await run_in_threadpool(enqueue, user, ip(request), loan, blob)
                )
            except ingestion.IngestionError as e:
                auth.audit(user, ip(request), "upload", "rejected")
                results.append(dict(status="failed", detail=str(e)))
    if not results:
        raise HTTPException(422, "Files required")
    return results


def valid_field(name, value):
    if not extraction.validate(name, value) or query.UNSAFE.search(value):
        return False
    if name == "address" and re.search(
        r"(?:[0-9][ -]*){7}|[a-z]{5}[0-9]{4}[a-z]", value, re.I
    ):
        return False
    return True


def visible(user, loan=None):
    docs = [d for d in rack.documents(user, loan) if d["retention_until"] > now()]
    seen = {}
    for d in docs:
        for f in d["fields"]:
            if f["status"] == "accepted" and f["field_name"] in (
                "account_number",
                "upi_id",
                "pan",
                "aadhaar",
                "full_name",
                "ifsc",
                "sanctioned_amount",
            ):
                seen.setdefault((d["loan_id"], f["field_name"]), set()).add(f["value"])
    for d in docs:
        d.pop("feedback", None)
        d.pop("pages", None)
        d.pop("history", None)
        for f in d["fields"]:
            name = f["field_name"]
            if f["status"] == "accepted" and (
                d.get("classification_status") == "pending"
                or len(seen.get((d["loan_id"], name), ())) > 1
            ):
                f["status"] = "pending"
                d["status"] = "pending"
            if name not in query.MASK and not valid_field(name, f["value"]):
                f["value"] = "Withheld"
                if f["status"] == "accepted":
                    f["status"] = "pending"
                    d["status"] = "pending"
                continue
            f["value"] = (
                auth.mask(name, f["value"])
                if f["status"] == "accepted" or "review" in user["permissions"]
                else "Withheld"
            )
        if d["status"] != "accepted":
            d["passages"] = []
    if "inventory" in user["permissions"]:
        for case in sorted({d["loan_id"] for d in docs}):
            items = [d for d in docs if d["loan_id"] == case]
            if any(
                d["status"] in ("failed", "processing")
                or d.get("classification_status") == "pending"
                for d in items
            ):
                continue
            stamp = max(d.get("modified_at", d["uploaded_at"]) for d in items)
            rev = hashlib.sha256(
                str(sorted((d["document_id"], d["revision"]) for d in items)).encode()
            ).hexdigest()[:16]
            for typ in ("checklist", "inventory"):
                fields = []
                for t in REQUIRED:
                    states = {d["status"] for d in items if d["doc_type"] == t}
                    val = (
                        "required"
                        if typ == "checklist"
                        else "accepted"
                        if "accepted" in states
                        else "pending"
                        if states
                        else "missing"
                    )
                    fields.append(
                        dict(
                            field_name=t,
                            value=val,
                            status="accepted",
                            page=1,
                            confidence=1,
                            bbox=[0, 0, 1, 1],
                        )
                    )
                docs.append(
                    dict(
                        document_id=f"{typ}-{case}-v1-{rev}",
                        doc_type=typ,
                        loan_id=case,
                        customer_id=items[0]["customer_id"],
                        fields=fields,
                        status="accepted",
                        uploaded_at=stamp,
                        page_count=1,
                        confidence=1,
                        passages=[],
                    )
                )
    return docs


@app.get("/api/documents")
def documents(request: Request):
    user = auth.require(request, "view")
    docs = visible(user)
    for d in docs:
        auth.audit(user, ip(request), "view", "ok", d["document_id"])
    return docs


def fetch(user, doc_id):
    d = rack.get(user, doc_id)
    if not d or d["retention_until"] <= now():
        raise HTTPException(404, "Document unavailable")
    return d


def reviewer(request, doc_id):
    user = auth.require(request, "review")
    auth.require(request, "original")
    d = fetch(user, doc_id)
    if d["uploaded_by"] == user["id"] or d["status"] not in ("pending", "accepted"):
        raise HTTPException(403, "Independent review required")
    return user, d


class Decision(BaseModel):
    index: int
    decision: Literal["approve", "correct", "reject"]
    value: str | None = Field(None, max_length=256)
    revision: int = Field(ge=1)
    attested: bool = False


@app.post("/api/review/{doc_id}")
def review(request: Request, doc_id: str, body: Decision):
    with lock:
        user, d = reviewer(request, doc_id)
        if body.revision != d["revision"]:
            raise HTTPException(409, "Refresh document")
        if body.decision == "correct" and not body.attested:
            raise HTTPException(422, "Confirm correction against the original page")
        if body.decision != "correct" and body.value is not None:
            raise HTTPException(422, "Only correction may change a reading")
        idx = body.index
        if idx == -1:
            kind = body.value or d["doc_type"]
            if body.decision == "reject" or kind not in extraction.SCHEMAS:
                raise HTTPException(422, "Select a valid type")
            if kind != d["doc_type"]:
                pages = json.loads(json.dumps(d["pages"]))
                pages[0]["lines"] = [
                    dict(text=kind.replace("_", " "), bbox=[0, 0, 1, 0.01])
                ] + [
                    line
                    for line in pages[0]["lines"]
                    if line["text"].casefold() not in extraction._TITLES
                ]
                d["fields"] = extraction.extract(pages)["fields"]
                for f in d["fields"]:
                    f["status"] = "pending"
                d["doc_type"] = kind
            d["classification_status"] = "accepted"
        else:
            if idx != -2 and not 0 <= idx < len(d["fields"]):
                raise HTTPException(422, "Invalid field")
            if idx == -2 and body.decision != "approve":
                raise HTTPException(422, "Approval only")
            shown = next(
                doc
                for doc in visible(user, d["loan_id"])
                if doc["document_id"] == doc_id
            )
            targets = (
                [
                    f
                    for i, f in enumerate(d["fields"])
                    if shown["fields"][i]["status"] == "accepted"
                    and f["confidence"] >= 0.85
                ]
                if idx == -2
                else [d["fields"][idx]]
            )
            for f in targets:
                value = body.value if body.decision == "correct" else f["value"]
                if body.decision != "reject" and (
                    not valid_field(f["field_name"], value)
                    or (f["field_name"] == "loan_id" and value != d["loan_id"])
                ):
                    raise HTTPException(422, "Invalid value")
                d.setdefault("feedback", []).append(
                    dict(
                        field=f["field_name"],
                        decision=body.decision,
                        changed=value != f["value"],
                        confidence=f["confidence"],
                        revision=d["revision"],
                    )
                )
                f.update(
                    value=value,
                    status="rejected" if body.decision == "reject" else "accepted",
                    reviewed_by=user["id"],
                    reviewed_at=now(),
                )
        if any(
            f["field_name"] == "loan_id" and f["value"] != d["loan_id"]
            for f in d["fields"]
        ):
            raise HTTPException(
                409, "Loan reference mismatch. Re-upload against the correct case."
            )
        d["passages"] = []
        d["modified_at"] = now()
        refresh(d)
        event = auth.audit(
            user, ip(request), "edit", "attempt:" + body.decision, doc_id
        )
        rack.save(user, d, event)
    return {"status": d["status"]}


def approve_passage(user, d, page, value, addr):
    if (
        d["status"] != "accepted"
        or not 1 <= page <= len(d["pages"])
        or query.UNSAFE.search(value)
        or not re.fullmatch(r"[A-Za-z ,.'-]{10,250}", value)
        or value not in [line["text"] for line in d["pages"][page - 1]["lines"]]
    ):
        raise HTTPException(422, "Select a safe complete source line")
    d["passages"].append(
        dict(
            value=value,
            page=page,
            field_name=f"passage_{len(d['passages']) + 1}",
            status="accepted",
            reviewed_by=user["id"],
            reviewed_at=now(),
        )
    )
    d["modified_at"] = now()
    event = auth.audit(user, addr, "edit", "attempt:passage", d["document_id"])
    rack.save(user, d, event)


class Passage(BaseModel):
    page: int
    value: str


@app.post("/api/narrative/{doc_id}")
def narrative(doc_id: str, body: Passage, request: Request):
    with lock:
        user, d = reviewer(request, doc_id)
        approve_passage(user, d, body.page, body.value, ip(request))
    return {"status": "accepted"}


@app.post("/api/reveal/{doc_id}/{index}")
def reveal(doc_id: str, index: int, request: Request):
    user = auth.require(request, "reveal")
    d = fetch(user, doc_id)
    if not 0 <= index < len(d["fields"]):
        raise HTTPException(404, "Field unavailable")
    if d["fields"][index]["field_name"] not in query.MASK:
        raise HTTPException(422, "This field is not revealable")
    auth.audit(user, ip(request), "reveal", "ok", doc_id)
    return {"value": d["fields"][index]["value"]}


@app.get("/api/original/{doc_id}")
def original(doc_id: str, request: Request):
    user = auth.require(request, "original")
    d = fetch(user, doc_id)
    if d["status"] not in ("accepted", "pending"):
        raise HTTPException(404, "Original unavailable")
    auth.audit(user, ip(request), "original", "ok", doc_id)
    blob = ingestion.read_original(doc_id)
    if hashlib.sha256(blob).hexdigest() != d["checksum"]:
        raise HTTPException(409, "Checksum mismatch")
    return Response(
        blob,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": 'attachment; filename="original.'
            + ingestion._format(blob)
            + '"'
        },
    )


@app.get("/api/original/{doc_id}/{page}")
def full_page(doc_id: str, page: int, request: Request):
    user = auth.require(request, "original")
    d = fetch(user, doc_id)
    if not 1 <= page <= d["page_count"]:
        raise HTTPException(404, "Page unavailable")
    auth.audit(user, ip(request), "original", "view", doc_id)
    return Response(ingestion.render_page(doc_id, page), media_type="image/png")


@app.get("/api/page/{doc_id}/{page}")
def preview(doc_id: str, page: int, request: Request):
    user = auth.require(request, "view")
    d = next((item for item in visible(user) if item["document_id"] == doc_id), None)
    if not d or not 1 <= page <= d["page_count"]:
        raise HTTPException(404, "Page unavailable")
    auth.audit(user, ip(request), "page", "ok", doc_id)
    rows = [f for f in d["fields"] + d["passages"] if f["page"] == page]
    im = Image.new("RGB", (1100, max(1450, len(rows) * 85 + 440)), "white")
    draw = ImageDraw.Draw(im)

    def line(x, y, text, size=26, bold=False, color="#203348"):
        font = ImageFont.truetype(
            "DejaVuSans" + ("-Bold" if bold else "") + ".ttf", size
        )
        draw.text((x, y), text, font=font, fill=color)

    line(70, 75, "SYNTHETIC     /     MASKED TRANSCRIPT", 22, True, "#466e73")
    line(70, 143, d["doc_type"].replace("_", " ").capitalize(), 46, True)
    line(
        70,
        222,
        f"{d['loan_id']}     /     {d['uploaded_at'][:19]} UTC     /     Page {page}",
        24,
    )
    for n, f in enumerate(rows):
        y = 320 + n * 85
        draw.line((70, y, 1030, y), fill="#dce5ea", width=2)
        line(70, y + 23, f["field_name"].replace("_", " ").capitalize(), 24, True)
        line(410, y + 23, str(f["value"])[:45], 22)
    line(70, im.height - 90, doc_id, 19)
    out = io.BytesIO()
    im.save(out, "PNG")
    return Response(out.getvalue(), media_type="image/png")


class Question(BaseModel):
    loan_id: str
    question: str = Field(min_length=1, max_length=1000)


@app.post("/api/query")
def ask(body: Question, request: Request):
    user = auth.require(request, "query")
    with lock:
        docs = visible(user, body.loan_id) if body.loan_id in user["loans"] else []
        result = query.answer(
            user,
            body.loan_id,
            body.question,
            docs,
            rack.search_documents,
            trace_id=request.state.trace_id,
        )
        revisions = {d["document_id"]: d.get("revision") for d in docs}
        for citation in result["citations"]:
            citation["revision"] = revisions[citation["document_id"]]
        if auth.current(request) != user:
            raise HTTPException(403, "Access changed")
        auth.audit(
            user,
            ip(request),
            "query",
            "answered" if result["citations"] else "refused",
            body.loan_id if docs else None,
        )
        return result


@app.get("/api/export/{loan}/{fmt}")
def export(loan: str, fmt: Literal["json", "csv"], request: Request):
    user = auth.require(request, "export")
    scope(user, loan)
    rows = [
        dict(
            document_id=d["document_id"],
            loan_id=loan,
            page=f["page"],
            field_name=f["field_name"],
            value=f["value"],
        )
        for d in visible(user, loan)
        if d["doc_type"] in extraction.SCHEMAS
        for f in d["fields"]
        if f["status"] == "accepted"
    ]
    auth.audit(user, ip(request), "export", fmt, loan)
    headers = {"Content-Disposition": f'attachment; filename="{loan}.{fmt}"'}
    if fmt == "json":
        return JSONResponse(rows, headers=headers)
    out = io.StringIO()
    writer = csv.DictWriter(
        out, fieldnames=["document_id", "loan_id", "page", "field_name", "value"]
    )
    writer.writeheader()
    for row in rows:
        if str(row["value"]).lstrip().startswith(("=", "+", "-", "@")):
            row["value"] = "'" + str(row["value"])
        writer.writerow(row)
    return Response(out.getvalue(), media_type="text/csv", headers=headers)


@app.get("/api/audit")
def audit_log(request: Request):
    user = auth.require(request, "audit")
    auth.audit(user, ip(request), "audit_view", "ok")
    events = auth.events(user)
    receipts = rack.receipts(user)
    for row in events:
        if row["event_id"] in receipts:
            row.update(receipts[row["event_id"]])
            row["outcome"] = "committed:" + row["outcome"].removeprefix("attempt:")
    return events


@app.get("/api/metrics")
def metrics(request: Request):
    user = auth.current(request)
    feedback = {}
    if "review" in user["permissions"]:
        auth.audit(user, ip(request), "feedback", "summary")
        for doc in rack.documents(user):
            for row in doc.get("feedback", []):
                group = feedback.setdefault(
                    row["field"], dict(decisions=0, corrections=0, rejections=0)
                )
                group["decisions"] += 1
                group["corrections"] += int(row["changed"])
                group["rejections"] += int(row["decision"] == "reject")
    path = Path(os.getenv("RACK_DIR", ".local")) / "accuracy.json"
    return {
        "feedback": feedback,
        "accuracy": json.loads(path.read_text()) if path.exists() else {},
    }


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid request"}, 422)
