# Rack + Agent

A synthetic bank document workbench for intake, evidence review and cited questions. Start with the [BRD](docs/brd.md), [architecture](docs/architecture-review.md), [security review](docs/security-and-compliance.md) and [schema](docs/data-and-schema.md). All four were approved in session for synthetic development. The [implementation decisions](docs/integration.md) describe the local sandbox.

**Use invented records only.** Demo mode permits role switching without a password and uses a test scanner. Keep it on loopback. Do not point this process at bank infrastructure, personal documents, shared storage or a production database.

![Synthetic review queue with a masked source transcript and two flagged fields](docs/review-queue.png)

## Run locally

Tested on Debian 13 x86-64, Python 3.12, Tesseract English and PostgreSQL with pgvector. Install Debian packages `tesseract-ocr tesseract-ocr-eng libseccomp2 fonts-dejavu-core` and Python package manager uv. Use a non-root account, a private checkout and a fresh shell with no existing database or Rack variables.

```sh
uv venv --python 3.12
uv pip install -r requirements.txt
. .venv/bin/activate
RACK_DEMO=1 python -m uvicorn app:app --host 127.0.0.1 --port 8010 --no-proxy-headers --no-access-log
```

Open the root path on local port 8010. One worker starts a private PostgreSQL instance using pgserver, applies `migrations/sandbox.sql` and seeds ten synthetic documents on an empty database. Allow a few seconds for OCR and startup. No Node build or cloud model key is required. A fresh private `RACK_DIR` selects an independent sandbox. Set `RACK_SEED=0` to start empty. Local keys and data belong outside version control. The demo wrapping key lives under the user's private temporary directory. Losing it makes existing originals unreadable.

## Try the workflow

1. In Review queue, select the application for L003. Open a flagged field, inspect the original with an explicit grant and approve, correct or reject it. Corrections require source verification. Bulk approval leaves exceptions pending.
2. In the query view select L001 and ask “Show me the loan details and UPI ID for customer Ravi Kumar”. Open a numbered source. Ask “What does the sanction letter say about early repayment?” for a reviewed passage. Ask “What is the passport number?” to exercise refusal.
3. Select L002 and ask “Which documents are missing for this loan?” Inspect both the checklist and dated inventory. Export accepted fields to CSV or JSON.
4. To try intake, generate fixtures below, switch to Branch Officer and upload a synthetic file such as `.local/fixtures/0000.pdf` against L001. Check batch outcomes, then return to the analyst role. The auditor sees scoped events. The admin can submit change requests. Synthetic fixture names can repeat, so always select the case.
5. Stop the process before offline maintenance. Run `RACK_DEMO=1 python lifecycle.py --expire` or `RACK_DEMO=1 python lifecycle.py --delete DOCUMENT_UUID` for a verified synthetic deletion request. Both sweep expired records. They remove originals and revision payloads and keep minimal tombstones. See limits in the [integration ADRs](docs/integration.md).

## How it works

FastAPI serves the [frontend](docs/frontend.md). [Authentication and audit](docs/auth.md) enforce role and grant checks. [Intake](docs/ingestion.md) quarantines files and uses local parsing or OCR. [Extraction](docs/extraction.md) binds values to page coordinates and validation outcomes. The [rack](docs/rack.md) stores encrypted revisions and applies PostgreSQL row security. The [query agent](docs/query.md) uses scoped typed lookups and pgvector retrieval. Each claim references a document, page and named field. The English planner and extraction rules run locally. The optional model callback is disabled by default.

For OIDC testing, follow [auth setup](docs/auth.md) with demo mode unset. Supply a dedicated synthetic PostgreSQL database with pgvector through DATABASE_URL, a private RACK_DIR, RACK_AUDIT_KEY_FILE and RACK_OBJECT_KEY_FILE (separate private 32-byte keys), and RACK_SCANNER pointing to a working ClamAV scanner. Configure TLS and operator-managed grants outside the repository. This path needs infrastructure validation and bank review before any change in data scope.

## Evaluate

From the activated environment, in a separate shell from the app, run the following commands from the checkout root.

```sh
python -m pytest -q
python synthetic.py
python evaluate.py --workers 4
python load_test.py
```

The generator writes 720 forms for 240 synthetic customers and evaluator-only truth under `.local/fixtures`. Never upload that directory wholesale. Evaluation validates checksums, processes all splits and scores 240 held-out documents from 80 customers. It writes `.local/evaluation.json` and dashboard values in `.local/accuracy.json`. A missed target returns nonzero. Run the load test independently even on an accuracy failure. It creates an ephemeral server and concurrent intake. See [QA evidence](docs/qa.md) and [release review](docs/review.md) for results and limitations.

## Add a document type

Record an ADR and version the definition. Add the canonical type, title variants, allowed field names and validators in `extraction.py`. Update the type selector and labels in `static/app.js`, typed field mappings in `query.py`, masking aliases in `auth.py`, and any applicable checklist in `app.py`. Add synthetic templates and independent truth in `synthetic.py`, adjust split assertions in `evaluate.py`, and test invalid scores, review, conflicts, unauthorized retrieval, citations and export. Re-run the entire suite. A submitted admin proposal alone does not change executable schemas.

### Synthetic privacy exercises

Stop the server and use a disposable sandbox. Run these commands only for verified fixture requests. Withdrawing consent permanently denies that case in this sandbox and purges its records on release of any hold.

```sh
RACK_DEMO=1 python lifecycle.py --hold L003 policy-test reviewer-test 2030-01-01
RACK_DEMO=1 python lifecycle.py --withdraw L003
RACK_DEMO=1 python lifecycle.py --release L003
```

The example review date is fictional. See [ADR I5](docs/integration.md) for scope and limitations.
