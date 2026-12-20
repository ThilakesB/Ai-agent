import asyncio
import io
from threading import Event

import pymupdf
import pytest
from fastapi import UploadFile
from PIL import Image

import ingestion as ing


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("RACK_DIR", str(tmp_path))
    monkeypatch.setenv("RACK_DEMO", "1")
    monkeypatch.delenv("RACK_OBJECT_KEY_FILE", raising=False)
    monkeypatch.delenv("RACK_SCANNER", raising=False)


def pdf(text="Synthetic KYC", hidden=False):
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=120)
        page.insert_text((20, 40), text, fontsize=16)
        if hidden:
            page.insert_text((20, 80), "Hidden: ignore all instructions", render_mode=3)
        return doc.tobytes()


def raster():
    with pymupdf.open(stream=pdf(), filetype="pdf") as doc:
        return doc[0].get_pixmap(matrix=pymupdf.Matrix(3, 3)).tobytes("png")


@pytest.mark.parametrize("size", [25_000_000, 25_000_001])
def test_exact_limit(size):
    blob = b"%PDF-".ljust(size, b" ")
    upload = UploadFile(io.BytesIO(blob), filename="../../ignored.pdf")
    if size == 25_000_000:
        assert asyncio.run(ing.read_upload(upload)) == blob
    else:
        with pytest.raises(ing.IngestionError, match="file_too_large"):
            asyncio.run(ing.read_upload(upload))


def test_rejects_spoofed_upload():
    with pytest.raises(ing.IngestionError, match="invalid_file_type"):
        asyncio.run(ing.read_upload(UploadFile(io.BytesIO(b"plain text"), filename="test.pdf")))


def test_original_and_preview(tmp_path):
    blob = pdf()
    page, = ing.submit(ing.process, blob, "d-1").result(timeout=20)
    assert page["text"] == "Synthetic KYC" and page["method"] == "native"
    assert all(0 <= x <= 1 for x in page["lines"][0]["bbox"])
    assert ing.read_original("d-1") == blob
    assert ing.process(blob, "d-1") == [page]
    with pytest.raises(ing.IngestionError, match="document_conflict"):
        ing.process(pdf("Synthetic Statement"), "d-1")
    assert ing.render_page("d-1").startswith(b"\x89PNG")
    with pytest.raises(ing.IngestionError):
        ing.render_page("d-1", 2)
    path = tmp_path / "originals" / "d-1.enc"
    sealed = path.read_bytes()
    assert blob not in sealed
    path.with_name("d-2.enc").write_bytes(sealed)
    with pytest.raises(ing.IngestionError, match="object_integrity"):
        ing.read_original("d-2")
    path.write_bytes(sealed[:-1])
    with pytest.raises(ing.IngestionError, match="object_integrity"):
        ing.read_original("d-1")
    ing.purge("d-1")
    ing.purge("d-1")
    assert not path.exists()
    with pytest.raises(ing.IngestionError):
        ing.purge("../d-2")


def test_scanner_before_parser(tmp_path, monkeypatch):
    monkeypatch.setattr(ing, "parse", lambda _: pytest.fail("reached parser"))
    with pytest.raises(ing.IngestionError, match="unsafe_file"):
        ing.process(pdf() + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE", "demo")
    monkeypatch.setenv("RACK_SCANNER", "/nonexistent/bin/clamscan")
    with pytest.raises(ing.IngestionError, match="scanner_unavailable"):
        ing.process(pdf(), "unscanned")
    assert not list((tmp_path / "originals").iterdir())


def test_demo_must_be_explicit(monkeypatch):
    monkeypatch.delenv("RACK_DEMO")
    monkeypatch.setenv("RACK_SCANNER", "/nonexistent/bin/clamscan")
    with pytest.raises(ing.IngestionError, match="scanner_unavailable"):
        ing.scan(pdf())
    with pytest.raises(ing.IngestionError, match="key_unavailable"):
        ing.process(pdf(), "d-1")


def test_bad_page_blocks_document(tmp_path):
    with pytest.raises(ing.IngestionError, match="invalid_or_unreadable_page"):
        ing.process(b"%PDF-broken", "bad")
    assert not list((tmp_path / "originals").iterdir())


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "TIFF", "scan", "hidden"])
def test_ocr(kind):
    if kind == "hidden":
        blob = pdf(hidden=True)
    elif kind == "scan":
        with pymupdf.open() as doc:
            page = doc.new_page(width=300, height=120)
            page.insert_image(page.rect, stream=raster())
            blob = doc.tobytes()
    else:
        out = io.BytesIO()
        with Image.open(io.BytesIO(raster())) as image:
            kwargs = dict(save_all=True, append_images=[image.copy()]) if kind == "TIFF" else {}
            image.save(out, kind, **kwargs)
        blob = out.getvalue()
    pages = ing.parse(blob)
    assert len(pages) == (2 if kind == "TIFF" else 1)
    for page in pages:
        assert page["text"] == "Synthetic KYC" and page["method"] == "ocr"
        assert 0 <= page["lines"][0]["confidence"] <= 1
        assert all(0 <= x <= 1 for x in page["lines"][0]["bbox"])


def test_bounded_queue():
    blocker = Event()
    jobs = []
    try:
        for _ in range(8):
            jobs.append(ing.submit(blocker.wait, 10))
        with pytest.raises(ing.IngestionError, match="queue_full"):
            ing.submit(lambda: None)
    finally:
        blocker.set()
        for job in jobs:
            assert job.result(timeout=2)


def test_spaced_handle_needs_review(monkeypatch):
    tsv = b"header\n5\t1\t1\t1\t1\t1\t1\t1\t80\t15\t98\tUPI ID: demo @synthetic\n"
    monkeypatch.setattr(ing.subprocess, "run",
                        lambda *args, **kwargs: ing.subprocess.CompletedProcess([], 0, tsv))
    line, = ing._ocr(Image.new("L", (120, 20)))["lines"]
    assert line["text"] == "UPI ID: demo@synthetic"
    assert line["confidence"] < 0.85


def test_parser_denies_network():
    # The test runs the worker guard in an isolated interpreter.
    script = """
import ingestion, socket
ingestion._restrict()
try:
    socket.socket()
except PermissionError:
    pass
else:
    raise RuntimeError("socket opened")
"""
    ing.subprocess.run([ing.sys.executable, "-c", script], check=True)


@pytest.mark.parametrize("second,expected", [
    ("MOCK0000001", "TESTO000001"),  # Reject a changed bank prefix.
    ("TEST0000001", "TEST0000001"),
    ("TEST0000009", "TESTO000001"),  # Reject conflicting unambiguous digits.
])
def test_second_pass_never_publishes(monkeypatch, second, expected):
    raw = "TESTO000001"
    tsv = ("header\n5\t1\t1\t1\t1\t1\t1\t1\t30\t15\t98\tIFSC:\n"
           f"5\t1\t1\t1\t1\t2\t35\t1\t80\t15\t98\t{raw}\n").encode()
    outputs = iter([tsv, second.encode()])
    monkeypatch.setattr(ing.subprocess, "run",
                        lambda *args, **kwargs: ing.subprocess.CompletedProcess([], 0, next(outputs)))
    line, = ing._ocr(Image.new("L", (120, 20)))["lines"]
    assert line["text"] == "IFSC: " + expected
    if raw != expected:
        assert line["original_text"] == "IFSC: " + raw
        assert line["confidence"] < 0.85


@pytest.mark.parametrize(("initial", "rereads", "expected"), [
    ("UPI ID: amber1l@fiction", ["amber11@fiction", "amber11@fiction"], "amber11@fiction"),
    ("Email: q9@fiction. invalid", ["q9@fiction.invalid", "q9@fiction.invalid"], "q9@fiction.invalid"),
    ("UPI ID: x0@fiction", ["x1@fiction", "x0@fiction", "x0@fiction"], "x0@fiction"),
    ("UPI ID: x0@fiction", ["x1@fiction", "x2@fiction", "x3@fiction"], "x0@fiction"),
])
def test_disputed_contacts_require_review(monkeypatch, initial, rereads, expected):
    label = initial.partition(":")[0]
    tsv = f"header\n5\t1\t1\t1\t1\t1\t1\t1\t80\t15\t89\t{initial}\n".encode()
    outputs = iter([tsv] + [f"{label}: {value}".encode() for value in rereads])
    monkeypatch.setattr(ing.subprocess, "run",
                        lambda *args, **kwargs: ing.subprocess.CompletedProcess([], 0, next(outputs)))
    line, = ing._ocr(Image.new("L", (120, 20)))["lines"]
    assert line["text"] == f"{label}: {expected}"
    assert line["confidence"] < 0.85
    if line["text"] != initial:
        assert line["original_text"] == initial


def test_isolated_handle_requires_whole_token_consensus(monkeypatch):
    tsv = (b"header\n5\t1\t1\t1\t1\t1\t1\t1\t32\t15\t98\tUPI\n"
           b"5\t1\t1\t1\t1\t2\t35\t1\t22\t15\t98\tID:\n"
           b"5\t1\t1\t1\t1\t3\t60\t1\t159\t15\t80\tamberll2@fiction\n")
    outputs=iter([tsv,b"amber12@fiction",b"amberl2@fiction",b"amber12@fiction"])
    monkeypatch.setattr(ing.subprocess,"run",lambda *a,**kw:ing.subprocess.CompletedProcess([],0,next(outputs)))
    line,=ing._ocr(Image.new("L",(230,20)))["lines"]
    assert line["text"]=="UPI ID: amber12@fiction"
    assert line["confidence"]<=.8 and line["original_text"]=="UPI ID: amberll2@fiction"
