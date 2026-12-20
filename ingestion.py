"""Synthetic intake. Only caller-authorized document IDs may reach this module."""
from __future__ import annotations

import io
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import BoundedSemaphore

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_BYTES = 25_000_000
MAX_PAGES = 40
MAX_PIXELS = 20_000_000
FORMAT = {
    b"%PDF-": "pdf",
    b"\x89PNG\r\n\x1a\n": "png",
    b"\xff\xd8\xff": "jpeg",
    b"II*\0": "tiff",
    b"MM\0*": "tiff",
}
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="intake")
_slots = BoundedSemaphore(8)


class IngestionError(ValueError):
    """Codes are safe to return to the caller."""


def submit(fn, *args):
    if not _slots.acquire(blocking=False):
        raise IngestionError("queue_full")
    try:
        future = _pool.submit(fn, *args)
    except Exception:
        _slots.release()
        raise
    future.add_done_callback(lambda _: _slots.release())
    return future


def _format(blob):
    if len(blob) > MAX_BYTES:
        raise IngestionError("file_too_large")
    for prefix, name in FORMAT.items():
        if blob.startswith(prefix):
            return name
    raise IngestionError("invalid_file_type")


async def read_upload(file) -> bytes:
    """File names and MIME headers cannot establish content type."""
    if (file.size or 0) > MAX_BYTES:
        raise IngestionError("file_too_large")
    buf = bytearray()
    while part := await file.read(min(256 * 1024, MAX_BYTES + 1 - len(buf))):
        buf.extend(part)
        if len(buf) > MAX_BYTES:
            raise IngestionError("file_too_large")
    _format(buf)
    return bytes(buf)


def scan(blob: bytes):
    """Require a working local ClamAV scanner except for an explicit fixture run."""
    scanner = os.getenv("RACK_SCANNER")
    if not scanner and os.getenv("RACK_DEMO") == "1":
        if b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE" in blob:
            raise IngestionError("unsafe_file")
        return
    try:
        result = subprocess.run(
            [scanner or "clamscan", "--alert-exceeds-max=yes", "--max-filesize=25M",
             "--max-scansize=100M", "--no-summary", "-"],
            input=blob, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise IngestionError("scanner_unavailable") from None
    if result.returncode == 1:
        raise IngestionError("unsafe_file")
    if result.returncode != 0:
        raise IngestionError("scanner_unavailable")


def _object(doc_id) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", str(doc_id)):
        raise IngestionError("invalid_id")
    directory = Path(os.getenv("RACK_DIR", ".local")) / "originals"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory / f"{doc_id}.enc"


def _wrapping_key() -> bytes:
    configured = os.getenv("RACK_OBJECT_KEY_FILE")
    if configured:
        path = Path(configured)
    elif os.getenv("RACK_DEMO") == "1":
        directory = Path("/tmp") / f"rack-synthetic-{os.getuid()}"
        directory.mkdir(mode=0o700, exist_ok=True)
        st = directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise IngestionError("key_unavailable")
        path = directory / "object.key"
        if not path.exists():
            # An atomic link ensures concurrent starters never see a partial key.
            with tempfile.NamedTemporaryFile(dir=directory) as key:
                key.write(os.urandom(32))
                key.flush()
                os.fsync(key.fileno())
                try:
                    os.link(key.name, path)
                except FileExistsError:
                    pass
    else:
        raise IngestionError("key_unavailable")
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or metadata.st_size != 32:
            raise IngestionError("key_unavailable")
        return path.read_bytes()
    except OSError:
        raise IngestionError("key_unavailable") from None


def _seal(key, data, context):
    nonce = os.urandom(12)
    return nonce + AESGCM(key).encrypt(nonce, data, context)


def _open(key, data, context):
    try:
        return AESGCM(key).decrypt(data[:12], data[12:], context)
    except (InvalidTag, ValueError):
        raise IngestionError("object_integrity") from None


def _decrypt(data, context):
    # Wrapped key occupies nonce + 32 bytes + authentication tag.
    key = _open(_wrapping_key(), data[:60], b"key:" + context)
    return _open(key, data[60:], b"body:" + context)


def read_original(doc_id) -> bytes:
    path = _object(doc_id)
    return _decrypt(path.read_bytes(), path.name.encode())


def purge(doc_id):
    _object(doc_id).unlink(missing_ok=True)


def process(blob: bytes, doc_id) -> list[dict]:
    """Only a verified, scanned and fully parsed object can become readable."""
    _format(blob)
    path = _object(doc_id)
    context = path.name.encode()
    key = os.urandom(32)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pending-") as pending:
        pending.write(_seal(_wrapping_key(), key, b"key:" + context))
        pending.write(_seal(key, blob, b"body:" + context))
        pending.flush()
        os.fsync(pending.fileno())
        pending.seek(0)
        if _decrypt(pending.read(), context) != blob:
            raise IngestionError("object_integrity")
        scan(blob)
        pages = parse(blob)
        try:
            os.link(pending.name, path)
        except FileExistsError:
            if read_original(doc_id) != blob:
                raise IngestionError("document_conflict") from None
    return pages


def _worker(blob, page=0):
    _format(blob)
    # No bearer tokens, connection strings, user files or filenames in arguments.
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "OMP_THREAD_LIMIT": "1"}
    with tempfile.TemporaryDirectory() as cwd:
        with subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).resolve()), str(page)],
            env=env, cwd=cwd, start_new_session=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as child:
            try:
                result, _ = child.communicate(blob, timeout=90)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate()
                raise IngestionError("parse_timeout") from None
            if child.returncode:
                raise IngestionError("invalid_or_unreadable_page")
            return result


def parse(blob: bytes) -> list[dict]:
    """For already scanned files and synthetic fixtures only."""
    return json.loads(_worker(blob))


def render_page(doc_id, page=1) -> bytes:
    """Original access only. This raster is unmasked."""
    if type(page) is not int or not 1 <= page <= MAX_PAGES:
        raise IngestionError("invalid_page")
    return _worker(read_original(doc_id), page)


def _box(rect, width, height):
    box = [max(0.0, min(1.0, coord / dim))
           for coord, dim in zip(rect, (width, height, width, height))]
    if box[0] >= box[2] or box[1] >= box[3]:
        raise IngestionError("invalid_box")
    return box


def _second_read(image, words, raw):
    """Re-read ambiguous OCR tokens from pixels, never promote an alternative."""
    if len(words) < 2:
        return raw
    token = words[-1][-1]
    label = raw[:-len(token)].strip().casefold()
    if label in {"ifsc:", "ifsc code:"} and re.fullmatch(
        r"[A-Z]{4}[OQ][0-9OQ]{5,7}", token
    ):
        # A zero is mandatory at position five. The suffix may contain letters,
        # so this reading is a review suggestion only.
        options = ["-c", "tessedit_char_blacklist=OQ"]
        pattern = r"[A-Z]{4}0[0-9]{6}"
    elif label in {"account number:", "account no:", "phone:", "aadhaar:"} and re.fullmatch(
        r"(?=.*[OQlI])[0-9OQlI]{6,18}", token
    ):
        options = ["-c", "tessedit_char_whitelist=0123456789"]
        pattern = r"[0-9]{6,18}"
    else:
        return raw
    left, top, right, bottom = words[-1][:4]
    pad = max(3, (bottom-top)//3)
    region = image.crop((max(0, left-pad), max(0, top-pad),
                         min(image.width, right+pad), min(image.height, bottom+pad)))
    buf = io.BytesIO()
    region.convert("L").save(buf, "PNG")
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "7", *options],
        input=buf.getvalue(), capture_output=True, timeout=5, check=True,
    )
    candidate = result.stdout.decode().strip()
    # Require both passes to agree on every unambiguous character.
    if (re.fullmatch(pattern, candidate)
            and re.sub(r"[0OQ]+", "0", re.sub(r"[lI]", "1", token)) == re.sub(r"[0OQ]+", "0", candidate)):
        return raw[:-len(token)] + candidate
    return raw


_CONTACT = re.compile(r"^(upi(?: id)?|email)\s*:\s*(.+)$", re.I)


def _contact_read(image, words, match):
    """Re-read a low-confidence contact line at independent scales.

    A replacement requires two whole readings. Never combine digits or domains
    from different candidates. The caller sends any disagreement for review.
    """
    from PIL import Image, ImageOps

    label, initial = match.groups()
    initial = re.sub(r"(?<=\w) *@ *(?=\w)", "@", initial)
    left, top, right, bottom, *_ = zip(*words)
    box = (min(left), min(top), max(right), max(bottom))
    width, height = box[2] - box[0], box[3] - box[1]
    if height <= 0 or width > height * 150:
        return initial, True
    region = ImageOps.autocontrast(image.crop(box).convert("L"))
    # Enlarged whole lines can split narrow glyphs into multiple letters.
    # Check the value alone at normal text heights when TSV isolated it.
    if label.casefold().startswith("upi") and len(words)>1 and words[-1][-1]==match[2]:
        token_box = words[-1][:4]
        crop = ImageOps.autocontrast(image.crop(token_box).convert("L"))
        if 0 < crop.height and crop.width <= 100 * crop.height:
            votes = []
            for h in (24,32,40):
                size = (max(1,round(crop.width*h/crop.height)),h)
                buf = io.BytesIO()
                glyphs = crop.resize(size,Image.Resampling.BICUBIC)
                ImageOps.expand(glyphs,12,255).save(buf,"PNG")
                result = subprocess.run(
                    ["tesseract","stdin","stdout","-l","eng","--psm","7"],
                    input=buf.getvalue(), capture_output=True, timeout=5, check=True)
                token = result.stdout.decode().strip()
                if re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9]+", token):
                    votes.append(token)
                    if votes.count(token)>=2:
                        return token, token!=initial or len(set(votes))>1
    readings = []
    for attempt, (scale, mode) in enumerate([(26, "7"), (52, "13"), (60, "7")], 1):
        size = max(1, round(region.width * scale / region.height)), scale
        line = region.resize(size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        ImageOps.expand(line, border=8, fill=255).save(buf, "PNG")
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", mode],
            input=buf.getvalue(), capture_output=True, timeout=5, check=True,
        )
        candidate = _CONTACT.fullmatch(result.stdout.decode().strip())
        if candidate and candidate[1].casefold() == label.casefold():
            token = candidate[2]
            if re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+", token):
                readings.append(token)
                if readings.count(token) >= 2:
                    return token, token != initial or attempt > 2
    return initial, True


def _ocr(image):
    # TSV preserves both line boundaries and word coordinates.
    png = io.BytesIO()
    image.convert("L").save(png, format="PNG", compress_level=1)
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
        input=png.getvalue(), capture_output=True, check=True, timeout=20,
    )
    groups = {}
    for row in result.stdout.decode().splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5" or not cols[11].strip():
            continue
        x, y, w, h = map(int, cols[6:10])
        groups.setdefault(tuple(cols[1:5]), []).append(
            (x, y, x + w, y + h, float(cols[10]), cols[11].strip())
        )
    lines = []
    for words in groups.values():
        left, top, right, bottom, conf, text = zip(*words)
        bbox = _box((min(left), min(top), max(right), max(bottom)), *image.size)
        raw = " ".join(text)
        normalized = _second_read(image, words, raw)
        disputed = False
        contact = _CONTACT.fullmatch(raw)
        if contact and (min(conf) < 90 or " " in contact[2] or "@" not in contact[2]):
            token, disputed = _contact_read(image, words, contact)
            normalized = raw[:contact.start(2)] + token
        # An alternative OCR reading or joining tokens requires human review.
        ceiling = 0.8 if disputed or raw != normalized else 1.0
        lines.append({"text": normalized, "bbox": bbox,
                      "confidence": max(0, min(ceiling, sum(conf) / (100 * len(conf))))})
        if raw != normalized:
            lines[-1]["original_text"] = raw
    return _page(lines, image.width, image.height, "ocr")


def _page(lines, width, height, method):
    text = "\n".join(line["text"] for line in lines)
    if not text.strip() or len(text) > 50_000:
        raise IngestionError("unreadable_page")
    return dict(lines=lines, text=text, width=width, height=height, method=method)


def _native(page):
    # Rasterize mixed, obscured, transparent or rotated pages to avoid invisible text.
    if page.rotation or any(kind != "fill-text" for kind, *_ in page.get_bboxlog()):
        return None
    width, height = page.rect.width, page.rect.height
    lines = []
    for block in page.get_text("dict", flags=0, sort=True)["blocks"]:
        for line in block.get("lines", []):
            if any(s["alpha"] < 255 or s["color"] == 0xFFFFFF or s["size"] < 5
                   for s in line["spans"]):
                return None
            text = "".join(s["text"] for s in line["spans"]).strip()
            if "\ufffd" in text:
                return None
            if text:
                lines.append(dict(text=text, confidence=1.0,
                                  bbox=_box(line["bbox"], width, height)))
    return _page(lines, width, height, "native") if lines else None


def _limit(width, height):
    if min(width, height) <= 0 or max(width, height) > 20_000 or width * height > MAX_PIXELS:
        raise IngestionError("image_too_large")


def _decode(blob, selected):
    import pymupdf
    from PIL import Image, ImageOps

    def png(image):
        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG")
        return out.getvalue()

    kind = _format(blob)
    pages = []
    if kind == "pdf":
        with pymupdf.open(stream=blob, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_repaired or not 1 <= len(doc) <= MAX_PAGES:
                raise IngestionError("invalid_pdf")
            for page in doc:
                if selected and page.number + 1 != selected:
                    continue
                _limit(int(page.rect.width * 3) + 1, int(page.rect.height * 3) + 1)
                native = None if selected else _native(page)
                if native:
                    pages.append(native)
                    continue
                pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), alpha=False)
                if selected:
                    return pix.tobytes("png")
                pages.append(_ocr(Image.frombytes("RGB", (pix.width, pix.height), pix.samples)))
    else:
        with Image.open(io.BytesIO(blob), formats=[kind.upper()]) as source:
            for index in range(MAX_PAGES + 1):
                try:
                    source.seek(index)
                except EOFError:
                    break
                if index == MAX_PAGES or (index and kind != "tiff"):
                    raise IngestionError("invalid_page_count")
                _limit(*source.size)
                frame = ImageOps.exif_transpose(source)
                if selected == index + 1:
                    return png(frame)
                if not selected:
                    pages.append(_ocr(frame))
    if selected or not pages:
        raise IngestionError("invalid_page")
    return json.dumps(pages, allow_nan=False).encode()


def _restrict():
    """Linux parser limits inherited by the OCR child."""
    import ctypes as c
    import errno
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(lib.seccomp_init(0x7fff0000))  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError
    for name in (b"socket", b"socketpair", b"connect", b"ptrace", b"process_vm_readv",
                 b"process_vm_writev", b"io_uring_setup"):
        syscall = lib.seccomp_syscall_resolve_name(name)
        if syscall >= 0 and lib.seccomp_rule_add(ctx, 0x50000 | errno.EPERM, syscall, 0):
            raise RuntimeError
    if lib.seccomp_load(ctx):
        raise RuntimeError
    lib.seccomp_release(ctx)


if __name__ == "__main__":
    _restrict()
    sys.stdout.buffer.write(_decode(sys.stdin.buffer.read(MAX_BYTES + 1), int(sys.argv[1])))
