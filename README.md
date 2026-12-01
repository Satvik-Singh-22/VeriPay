# VeriPay — Invoice Processing System

VeriPay is an end-to-end accounts-payable system that accepts vendor invoice PDFs, extracts and
validates them, matches them to purchase orders, applies deterministic business rules, and produces
an explainable decision with a full audit trail. It **recommends** a decision; it never releases or
triggers payments.

---

## Prerequisites

| Tool | Version |
|------|---------|
| Python | 3.11+ |
| PostgreSQL | 14+ (SQLite with WAL is acceptable for a single-node demo) |
| Tesseract OCR | 5.x (`tesseract --version`) |
| poppler-utils | any recent (`pdfinfo --version`) |

---

## Setup

```bash
# 1. Clone the repo
git clone https://github.com/<your-username>/veripay.git
cd VeriPay

# 2. Create a virtual environment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# 3. Install the package and dev dependencies
pip install -e ".[dev]"

# 4. Configure environment
cp .env.example .env
# Edit .env and set DATABASE_URL (and SECRET_KEY for production)

# 5. Run database migrations
alembic upgrade head

# 6. Load sample reference data (vendors, aliases, POs and PO lines)
python -m scripts.load_fixtures
# Excel alternative (sheets: vendors, vendor_aliases, purchase_orders, po_lines)
python -m scripts.load_fixtures --excel path/to/reference.xlsx

# 7. Start the development server
uvicorn app.api.main:app --reload
```

---

## Run commands

```bash
# Tests
pytest

# Lint
ruff check .

# Type check
mypy app

# Import-layer contract check
lint-imports
```

---

## Architecture overview

```
app/
  api/            FastAPI routes
  pipeline/       Stage runner, DB-backed job queue, idempotent stages
  ocr/            OcrEngine interface, Tesseract implementation, preprocessing
  contracts/      Neutral canonical invoice, statuses and reason codes
  extraction/     Canonical schema mapping, field evidence, source verification
  normalisation/  Dates, numbers, currency, units, names, invoice-number keys
  evidence/       Vendor lookup, PO candidates, duplicates, balances
  decision/       Pure decide(), rules, explanation templates
  db/             SQLAlchemy models, Alembic migrations, repositories
  policy/         Loader, validator, versioning
  tax/            GST rules behind a tax-rule interface
```

Layers 3 (`extraction`) and 6 (`decision`) never import each other — enforced by import-linter.
Both import the neutral `contracts` package. The `decide()` function is a pure function of
(canonical invoice, evidence, policy) with no DB access, network calls, clock reads or randomness.

---

## Security

- Uploads, the invoice list, audit trails and reprocessing require authentication. JSON clients
  send `Authorization: Bearer <token>`; the browser UI uses an HMAC-SHA256 signed, expiring,
  `HttpOnly` session cookie. Set `SECRET_KEY` in production and tune `SESSION_TTL_SECONDS`.
- Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN` and
  `Referrer-Policy: no-referrer`.
- Logs are scrubbed of invoice content before they reach a handler. Application logs carry ids,
  stages, actors, results and reason codes only.
- Encrypted local storage is optional. Set `STORAGE_ENCRYPTION_KEY` to a Fernet key and install
  the `cryptography` package to encrypt PDFs at rest; without it, files are stored `0600`.

## Data retention

The data-retention window defaults to 7 years (`RETENTION_DAYS=2555`) and covers original and
rejected PDFs under `var/`, `audit_events`, `decision_runs`, `validation_results`, `review_actions`
and the policy versions used to make past decisions. Operators are responsible for scheduling
deletion at the end of the window; the application never deletes audit history implicitly.

---

## Project milestones

See `docs/MILESTONES.md` for the full task backlog and progress tracker.
See `docs/INVOICE_SYSTEM_SPEC.md` for the authoritative system specification.

---

## Contributing

Read `CONTRIBUTING.md` and `AGENTS.md` before opening a pull request. Run the full check suite:

```bash
pytest
ruff check .
mypy app
lint-imports
```

---

## Security

Please report vulnerabilities privately using GitHub's security advisory flow. See
`SECURITY.md` for details. Never include invoice contents, credentials or personal data in an
issue or pull request.

---

## License

MIT. See `LICENSE`.

