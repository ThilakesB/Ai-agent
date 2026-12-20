# Ingestion and OCR handoff

Implements the synthetic path for [S01, S03 and S05](brd.md), following [ADR 03](architecture-review.md) and [ADR 06–08](security-and-compliance.md). The API owns case authorization, batch outcomes, deduplication, audit and lifecycle state. The ingestion worker accepts an opaque, server-assigned document ID only after that check.

## ADR IN-1 — Bound upload and parsing

Read each multipart item with a 25,000,000-byte inclusive limit. Identify PDF, PNG, JPEG and TIFF by signature, then require successful decoding of every page. File names and MIME are untrusted. The web server must separately cap the entire request before multipart spooling and encrypt any temporary volumes. A mixed batch can retain valid siblings.

Use two worker threads with a total limit of eight queued or running jobs per process. Saturation returns `queue_full`. Each parser runs in a fresh Linux process with a minimal environment, a private working directory, no inherited application descriptors, a 1 GiB address-space ceiling, a 60-second CPU limit per process, a 90-second wall timeout and a seccomp filter denying new sockets. OCR children inherit these limits and have a 20-second invocation timeout. The parser accepts up to 40 pages with a maximum of 20 million pixels per rendered frame. Reject corrupt, password-protected, over-limit and unreadable documents. These operational limits need bank validation.

The sandbox prioritizes bounded resource use and drops queued work on restart. Before deployment, connect a durable transactional outbox, retry leases, stale-job recovery and quarantine cleanup, and enforce dedicated worker identities, isolated filesystems and infrastructure network policy. The syscall filter alone does not isolate files readable by the service account.

## ADR IN-2 — Quarantine, scan and encrypt

`process(blob, doc_id)` stages an encrypted file, verifies authenticated decryption, scans before parsing and publishes a successful original through an atomic link. Reusing an ID cannot overwrite a different original. Each version has a fresh AES-256-GCM data key wrapped by a separate AES-256-GCM key. Both layers authenticate the document identity. The wrapped key and ciphertext live together under `RACK_DIR/originals`. Purging unlinks both. The API must block access and jobs before deletion, reconcile crashes and separately handle backups.

Set `RACK_SCANNER` to the absolute local ClamAV clamscan executable or rely on the system executable. A nonzero exit, missing scanner or timeout blocks intake. By default a private 32-byte wrapping key file must be provided via `RACK_OBJECT_KEY_FILE` outside the repository. Restrict file permissions to the owner. Use a managed regional KMS and an independently verified scanner deployment before any production use.

With explicit `RACK_DEMO=1` and no configured scanner the synthetic simulation only detects an EICAR test marker. It cannot stop malware. In this mode an unconfigured key file is generated in an owner-only directory at `/tmp/rack-synthetic-$UID/object.key`. Losing the temporary key prevents reading previous originals. Only use trusted synthetic fixtures. Failed files are removed from local staging and must be resubmitted.

## ADR IN-3 — Preserve page evidence

Use PyMuPDF native text on simple, opaque text pages. Render mixed, hidden, rotated or image-only pages and run English Tesseract. Page order is preserved, with top-left normalized line rectangles and mean word confidence. Native confidence represents transcription only. It cannot establish a valid field. Other scripts, difficult layouts, unsupported PDF visibility tricks and accuracy calibration require additional evaluation.

For ambiguous IFSC and numeric words, run a constrained second OCR pass on the source crop. Only suggest a format-compatible reading consistent with unambiguous characters. Preserve the initial line as `original_text` on the page object whenever a reading changes, including email or UPI whitespace normalization. Cap such lines at 0.80 to force review. Never promote a secondary reading without review.

`parse(blob)` is for scanned input or trusted evaluation fixtures. `read_original(doc_id)` and `render_page(doc_id, page)` return unmasked bytes. Require a logged, explicit original-view grant even for rasterized output. Never expose the originals directory statically.

## Verification

Install Debian packages `libseccomp2`, `tesseract-ocr` and `tesseract-ocr-eng` alongside project Python dependencies. From the repository root run `.venv/bin/python -m pytest -q tests/test_ingestion.py`. The suite exercises byte limits, MIME spoofing, scanner outage and ordering, encryption and tamper rejection, previews, purge, queue pressure, blocked sockets, multi-frame TIFF, scanned PDF, hidden PDF text, JPEG, PNG and guarded OCR alternatives. The scanner tests simulate failure and detection. They do not validate a live antivirus database.

## ADR IN-4 — Recheck uncertain contact lines against the source image

A single OCR pass can split an email domain or mistake a narrow glyph for two characters. When an English UPI ID or email line has a word below 90% confidence, unexpected spaces or a missing at-sign, crop the full line using its detected box. Adjust contrast and rerun Tesseract with two line heights and segmentation modes. A third scale resolves ties. Use only complete candidates from matching labels. Two valid, identical readings are necessary to replace a token. A tie retains the initial reading. Any changed reading, unresolved dispute or third pass caps confidence at 0.80 for review. Word spacing around the at-sign can be joined for review as in ADR IN-3. No component of a handle is inferred from customer details, fixture truth or bank names.

On the approved synthetic generator's 40 calibration emails and 56 calibration UPI IDs, all 96 values matched printed text before review. A diagnostic development sample also reproduced all eight values across five UPI IDs and three emails. These are development measurements only. Tesseract passes reuse one engine and can share errors. QA must check held-out accuracy, review rates and incorrect automatic acceptances separately.

## ADR IN-5 — Read isolated payment handles at text scale

Development OCR showed a narrow glyph could split into two characters when the entire line was enlarged. If TSV gives a separate word box for the complete UPI handle, first read that box at heights of 24, 32 and 40 pixels, stopping on agreement between two whole valid readings. Preserve the first-pass evidence and cap a replacement or a dispute at 0.80. If the crop is unsuitable or lacks consensus, use the full-line checks above. No template value, stored identity or expected suffix is used. These extra passes increase processing time on uncertain scans.
