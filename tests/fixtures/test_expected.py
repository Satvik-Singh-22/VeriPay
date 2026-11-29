"""Tests for the T0.6 fixture plan and expected-result stubs."""

from __future__ import annotations

import json
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC_PATH = REPO_ROOT / "docs" / "INVOICE_SYSTEM_SPEC.md"
PLAN_PATH = REPO_ROOT / "fixtures" / "PLAN.md"
EXPECTED_DIR = REPO_ROOT / "fixtures" / "expected"
VALID_DECISIONS = {"APPROVED", "NEEDS_REVIEW", "REJECTED"}


def _section(heading: str) -> str:
    text = SPEC_PATH.read_text(encoding="utf-8")
    # Split on a horizontal rule at the start of a line, not the table's
    # ``| --- |`` separator row.
    return text.split(heading, 1)[1].split("\n---", 1)[0]


def _reason_codes() -> set[str]:
    section = _section("## 5. Decision matrix and reason codes")
    return set(re.findall(r"\|\s*([A-Z][A-Z0-9_]+)\s*\|\s*$", section, re.MULTILINE))


def _spec_s11_rows() -> list[list[str]]:
    section = _section("## 11. Testing")
    rows: list[list[str]] = []
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if all(set(cell) <= {"-", ":"} for cell in cells):
            continue
        rows.append(cells)
    return rows[1:]  # drop the header row


def test_every_spec_s11_fixture_has_a_stub() -> None:
    """The expected files cover every row of the Spec s11 table exactly once."""
    spec_rows = _spec_s11_rows()
    assert len(spec_rows) == 16

    entries = [
        (path, json.loads(path.read_text(encoding="utf-8")))
        for path in sorted(EXPECTED_DIR.glob("*.json"))
    ]
    assert len(entries) == 16

    covered = {entry["spec_row"] for _, entry in entries}
    assert covered == set(range(1, len(spec_rows) + 1))

    for path, entry in entries:
        assert isinstance(entry["spec_row"], int), path
        assert entry["spec_description"] == spec_rows[entry["spec_row"] - 1][0], path


def test_expected_files_parse_and_reference_valid_reason_codes() -> None:
    """Every expected decision and reason code is valid, and PLAN.md lists the fixture."""
    valid_reason_codes = _reason_codes()
    plan_text = PLAN_PATH.read_text(encoding="utf-8")
    fixture_ids: set[str] = set()
    document_names: set[str] = set()

    for path in sorted(EXPECTED_DIR.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        fixture_id = entry["fixture_id"]
        assert fixture_id not in fixture_ids, f"duplicate fixture_id: {fixture_id}"
        fixture_ids.add(fixture_id)
        assert fixture_id in plan_text, f"{fixture_id} missing from fixtures/PLAN.md"

        documents = entry["documents"]
        assert documents, f"{path} has no documents"
        for document in documents:
            filename = document["document"]
            assert filename.endswith(".pdf"), filename
            assert filename not in document_names, f"duplicate document name: {filename}"
            document_names.add(filename)

            expected = document["expected"]
            decisions = expected["decisions"]
            reason_codes = expected["reason_codes"]
            assert decisions, f"{filename} has no expected decisions"
            assert set(decisions) <= VALID_DECISIONS, (filename, decisions)
            assert reason_codes, f"{filename} has no expected reason codes"
            assert set(reason_codes) <= valid_reason_codes, (filename, reason_codes)

            if decisions == ["APPROVED"]:
                assert "ALL_CHECKS_PASSED" in reason_codes, filename
