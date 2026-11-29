# VeriPay — Agent & Coding Guidelines

Read this file, `docs/MILESTONES.md` and the relevant spec sections **before every task**.

---

## Hard rules (Spec section 1 — non-negotiable)

1. The system **recommends and records** a decision. It never releases or triggers payments.
2. The **decision engine is deterministic**: a pure function of (canonical invoice, evidence, policy).
   No DB access, network, clock or randomness inside it.
3. **Extraction and decision logic never import each other.** They communicate only through the
   persisted, versioned canonical invoice record.
4. An LLM (if used) may appear only in extraction, and optionally as a PO-candidate suggester.
   It **cannot** produce a PO number that is not in the PO table, and it **never** sets a decision.
5. Every extracted critical value must be **verified against the source text** (found verbatim after
   normalisation in the native text or OCR output). Values failing this check are treated as missing.
6. **Never invent missing data.** Missing means null, and a legitimately stated zero is 0.
   Null tax is not zero tax.
7. When uncertain, **prefer NEEDS_REVIEW over APPROVED**. The false approval rate is the most
   important metric.
8. Human corrections create a **new extraction version** (never edit in place) and re-run
   normalisation, evidence gathering and the decision engine. Overrides go through the same rules.
9. Every pipeline stage and every human action writes an **audit event**.
10. All thresholds and per-rule severities live in a **versioned policy file**, not in code.
11. Do not log invoice contents. Log ids, stages and reason codes only.

---

## Run commands

```bash
pytest          # run all tests
ruff check .    # lint
mypy app        # type check
lint-imports    # import-layer contract check
```

---

## Import-layer contracts

- `app.decision` must **not** import `app.db`, `app.extraction`, `app.ocr`, or `app.api`.
- `app.extraction` must **not** import `app.decision` or `app.evidence`.
- `app.contracts` is the neutral shared layer; it must **not** import any application layer.
  Both extraction and decision may import `app.contracts`.

Enforced by import-linter (`.importlinter`). A failing contract is a build failure.

---

## Ambiguity protocol

Choose the conservative behaviour (prefer NEEDS_REVIEW over APPROVED) and record the assumption
in `docs/ASSUMPTIONS.md`.
