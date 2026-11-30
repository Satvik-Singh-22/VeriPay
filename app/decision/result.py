"""Decision result and finding dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Finding:
    rule_id: str
    status: str  # passed | failed | skipped
    severity: str | None = None  # review | reject | None
    reason_code: str | None = None
    inputs: dict[str, Any] = field(default_factory=dict)
    message: str = ""


@dataclass
class DecisionResult:
    decision: str  # APPROVED | NEEDS_REVIEW | REJECTED
    findings: list[Finding] = field(default_factory=list)
    explanation: str = ""

    def failed(self) -> list[Finding]:
        return [f for f in self.findings if f.status == "failed"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "findings": [f.__dict__ for f in self.findings],
            "explanation": self.explanation,
        }
