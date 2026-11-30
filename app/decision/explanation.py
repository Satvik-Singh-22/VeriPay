"""Template-based explanation generation (T2.6)."""

from __future__ import annotations

from typing import Any

from app.decision.result import DecisionResult


def generate_explanation(result: DecisionResult, invoice: Any = None, evidence: Any = None) -> str:
    lines = []
    lines.append(f"Decision: {result.decision}")
    failed = result.failed()
    passed = [f for f in result.findings if f.status == "passed"]
    lines.append(f"Passed checks: {len(passed)}; Failed checks: {len(failed)}")
    for f in failed:
        rc = f.reason_code or f.rule_id
        lines.append(f"- {rc}: {f.message}")
    if evidence is not None and getattr(evidence, "po", None) is not None:
        po = evidence.po
        if po.selected_po:
            lines.append(f"Selected PO: {po.selected_po} ({po.selection_basis})")
        if po.candidates:
            lines.append(f"PO candidates: {len(po.candidates)}")
    # duplicate
    if evidence is not None and getattr(evidence, "duplicates", None) is not None:
        hits = evidence.duplicates.hits
        if hits:
            lines.append(f"Duplicates: {len(hits)} hit(s)")
    return "\n".join(lines)


def attach_explanation(
    result: DecisionResult, invoice: Any = None, evidence: Any = None
) -> DecisionResult:
    result.explanation = generate_explanation(result, invoice, evidence)
    return result
