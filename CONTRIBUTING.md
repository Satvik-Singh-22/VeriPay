# Contributing to VeriPay

Thanks for contributing. VeriPay records and explains invoice decisions; it never releases or
triggers payments. Correctness and auditability matter more than speed.

## Before you start

Read these in order:

1. `AGENTS.md` — hard rules and local gotchas.
2. `docs/INVOICE_SYSTEM_SPEC.md` — the source of truth.
3. `docs/MILESTONES.md` — task order, acceptance criteria and current state.
4. `docs/ASSUMPTIONS.md` — decisions already made where the spec was ambiguous.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
python -m scripts.load_fixtures
```

## Development workflow

- Work one task at a time in dependency order.
- Write or update tests first. Never weaken, skip or delete a test to make a change pass.
- Keep changes consistent with the surrounding code and the layer boundaries.
- Update `docs/MILESTONES.md` and `docs/ASSUMPTIONS.md` when a task or assumption changes.
- Use commit messages in the form `T<id>: <title>` where a milestone task applies.

## Checks

Run all of these before opening a pull request:

```bash
pytest
ruff check .
mypy app
lint-imports
```

`pytest` also exercises the Alembic SQLite round-trip and the import-linter contracts.

## Hard rules

- The system recommends and records a decision. It never releases or triggers payments.
- `decide()` is deterministic and pure: no DB, network, clock or randomness.
- `app.extraction` and `app.decision` never import each other. Shared models live in
  `app.contracts`.
- Never invent missing data. Null means not stated; 0 means a stated zero.
- Prefer `NEEDS_REVIEW` over `APPROVED` when uncertain.
- Human corrections create a new extraction version; they never edit in place.
- Every pipeline stage and human action writes an audit event.
- Thresholds and rule severities live in `policy/policy.yaml`, not code.
- Do not log invoice contents. Log ids, stages and reason codes only.

## Pull requests

- Keep the change focused and explain the behaviour change.
- Include test evidence and any migration notes.
- Do not commit `.env`, local databases, generated PDFs, credentials, or real invoice data.
- Fill in the pull request template checklist.
