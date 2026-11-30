"""Tests for VeriPay policy schema, loader, caching, and DB versioning."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import PolicyVersion
from app.policy.loader import (
    DEFAULT_POLICY_PATH,
    clear_policy_cache,
    get_active_policy,
    get_latest_policy_version,
    load_policy,
    publish_policy_version,
)
from app.policy.schema import Policy


@pytest.fixture(autouse=True)
def _reset_policy_cache() -> Iterator[None]:
    """Ensure every test runs with a clean policy cache."""
    clear_policy_cache()
    yield
    clear_policy_cache()


def _base_policy_dict() -> dict[str, Any]:
    """Load the default policy.yaml into a mutable dictionary for mutation tests."""
    return copy.deepcopy(yaml.safe_load(DEFAULT_POLICY_PATH.read_text(encoding="utf-8")))


def _write_yaml(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def test_load_default_policy_matches_spec_defaults() -> None:
    """load_policy() loads policy/policy.yaml cleanly with Spec s4 defaults."""
    policy = load_policy()

    assert policy.policy_version == 3
    assert policy.confidence.accept_at_or_above == 0.90
    assert policy.confidence.review_band_low == 0.75
    assert policy.confidence.critical_fields == [
        "vendor.name",
        "invoice_number",
        "invoice_date",
        "currency",
        "grand_total",
        "po_number",
        "line_items[].quantity",
        "line_items[].line_total",
    ]
    assert policy.required_fields == [
        "vendor.name",
        "invoice_number",
        "invoice_date",
        "currency",
        "grand_total",
    ]
    assert policy.supported_document_types == ["invoice"]
    assert policy.tolerances.invoice_total_vs_expected.auto_approve_abs == Decimal("50")
    assert policy.tolerances.invoice_total_vs_expected.auto_approve_pct == Decimal("0.5")
    assert policy.tolerances.invoice_total_vs_expected.high_severity_pct == Decimal("5")
    assert policy.tolerances.unit_price_vs_po.auto_approve_abs == Decimal("1")
    assert policy.tolerances.unit_price_vs_po.auto_approve_pct == Decimal("0.5")
    assert policy.tolerances.line_arithmetic_abs == Decimal("1")
    assert policy.tolerances.invoice_arithmetic_abs == Decimal("5")
    assert policy.tolerances.quantity_over_remaining_pct == Decimal("0")
    assert policy.tolerances.cumulative_over_po_value == Decimal("0")
    assert policy.po_matching.min_score == 0.80
    assert policy.po_matching.min_lead_over_second == 0.15
    assert policy.po_matching.weights.sku == 0.30
    assert policy.po_matching.weights.description == 0.20
    assert policy.po_matching.weights.quantity == 0.15
    assert policy.po_matching.weights.unit_price == 0.15
    assert policy.po_matching.weights.date_proximity == 0.05
    assert policy.po_matching.weights.total_amount == 0.15
    assert policy.duplicates.invoice_number_normalisation == [
        "uppercase",
        "strip_non_alphanumeric",
        "strip_leading_zeros_in_numeric_part",
    ]
    assert policy.duplicates.consider_states == ["approved", "in_review"]
    assert policy.reservations.provisional_for_review is True
    assert policy.reservations.provisional_expiry_days == 14
    assert policy.reservations.on_expiry == "release"
    assert policy.approval.second_approver_threshold == Decimal("100000")
    assert policy.intake.max_file_mb == 10
    assert policy.document_processing.min_native_chars_per_page == 20
    assert policy.document_processing.min_native_words_per_page == 3
    assert policy.document_processing.render_dpi == 300
    assert policy.validation.invoice_date_max_future_days == 0
    assert policy.validation.invoice_date_max_age_days == 3650
    assert policy.validation.gstin_checksum_required is True
    assert policy.rules.VENDOR_BLOCKED == "reject"
    assert policy.rules.PO_CANCELLED == "reject"
    assert policy.rules.DUPLICATE_CONFIRMED == "reject"
    assert policy.rules.severity_for("AMOUNT_VARIANCE") == "review"


def test_tolerances_are_parsed_as_decimal_not_float() -> None:
    """The YAML loader keeps tolerance values exact as Decimal."""
    policy = load_policy()

    assert isinstance(policy.tolerances.invoice_total_vs_expected.auto_approve_pct, Decimal)
    assert isinstance(policy.tolerances.invoice_total_vs_expected.high_severity_pct, Decimal)
    assert isinstance(policy.tolerances.line_arithmetic_abs, Decimal)
    assert isinstance(policy.approval.second_approver_threshold, Decimal)


def test_every_critical_and_required_field_resolves_against_schema() -> None:
    """Every configured critical/required field is a real canonical-invoice path."""
    from app.contracts.invoice import resolve_field_path

    policy = load_policy()
    for field_path in [*policy.confidence.critical_fields, *policy.required_fields]:
        assert resolve_field_path(field_path) is not None, field_path


def test_critical_and_required_fields_reject_unknown_paths(tmp_path: Path) -> None:
    """Field paths that do not resolve against the schema are rejected."""
    data = _base_policy_dict()
    data["confidence"]["critical_fields"].append("line_items.quantity")
    bad_path = _write_yaml(tmp_path / "bad_field.yaml", data)
    with pytest.raises(ValidationError, match="invalid field path"):
        load_policy(bad_path)

    data = _base_policy_dict()
    data["required_fields"].append("vendor.unknown")
    bad_path = _write_yaml(tmp_path / "bad_required.yaml", data)
    with pytest.raises(ValidationError, match="invalid field path"):
        load_policy(bad_path)


def test_unknown_consider_state_is_rejected(tmp_path: Path) -> None:
    """duplicates.consider_states must use real DB invoice status names."""
    data = _base_policy_dict()
    data["duplicates"]["consider_states"] = ["approved", "pending_review"]

    bad_path = _write_yaml(tmp_path / "bad_states.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


def test_invoice_status_literal_and_status_set_agree() -> None:
    """The InvoiceStatus Literal and INVOICE_STATUSES cannot drift apart."""
    from typing import get_args

    from app.contracts.statuses import INVOICE_STATUSES, InvoiceStatus

    assert set(get_args(InvoiceStatus)) == INVOICE_STATUSES


def test_reason_code_literal_and_reason_set_agree() -> None:
    """The ReasonCode Literal and REASON_CODES cannot drift apart."""
    from typing import get_args

    from app.contracts.reason_codes import REASON_CODES, ReasonCode

    assert set(get_args(ReasonCode)) == REASON_CODES


@pytest.mark.parametrize(
    ("section", "key"),
    [
        ("confidence", None),
        ("required_fields", None),
        ("supported_document_types", None),
        ("tolerances", None),
        ("po_matching", None),
        ("duplicates", None),
        ("reservations", None),
        ("approval", None),
        ("intake", None),
        ("document_processing", None),
        ("validation", None),
        ("rules", None),
        ("confidence", "accept_at_or_above"),
        ("tolerances", "line_arithmetic_abs"),
        ("tolerances", "invoice_total_vs_expected"),
        ("po_matching", "weights"),
        ("reservations", "provisional_expiry_days"),
        ("reservations", "on_expiry"),
        ("approval", "second_approver_threshold"),
        ("intake", "max_file_mb"),
        ("document_processing", "render_dpi"),
        ("validation", "gstin_checksum_required"),
    ],
)
def test_missing_required_keys_raises_validation_error(
    tmp_path: Path,
    section: str,
    key: str | None,
) -> None:
    """Missing required top-level or nested keys in YAML raises ValidationError."""
    data = _base_policy_dict()
    if key is None:
        del data[section]
    else:
        del data[section][key]

    bad_path = _write_yaml(tmp_path / "missing.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


@pytest.mark.parametrize(
    ("path_keys", "value"),
    [
        (("tolerances", "invoice_total_vs_expected", "auto_approve_abs"), -1),
        (("tolerances", "invoice_total_vs_expected", "auto_approve_pct"), -0.1),
        (("tolerances", "invoice_total_vs_expected", "high_severity_pct"), -5),
        (("tolerances", "unit_price_vs_po", "auto_approve_abs"), -0.5),
        (("tolerances", "unit_price_vs_po", "auto_approve_pct"), -1),
        (("tolerances", "line_arithmetic_abs"), -1),
        (("tolerances", "invoice_arithmetic_abs"), -5),
        (("tolerances", "quantity_over_remaining_pct"), -0.01),
        (("tolerances", "cumulative_over_po_value"), -10),
        (("document_processing", "min_native_chars_per_page"), -1),
        (("document_processing", "render_dpi"), 10),
        (("validation", "invoice_date_max_age_days"), -1),
    ],
)
def test_negative_tolerance_raises_validation_error(
    tmp_path: Path,
    path_keys: tuple[str, ...],
    value: float | int,
) -> None:
    """Negative tolerance thresholds raise ValidationError."""
    data = _base_policy_dict()
    target: dict[str, Any] = data
    for key in path_keys[:-1]:
        target = target[key]
    target[path_keys[-1]] = value

    bad_path = _write_yaml(tmp_path / "neg_tol.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


def test_high_severity_variance_threshold_must_not_be_below_auto_approve(
    tmp_path: Path,
) -> None:
    """high_severity_pct must be ordered after auto_approve_pct."""
    data = _base_policy_dict()
    data["tolerances"]["invoice_total_vs_expected"]["auto_approve_pct"] = 10
    data["tolerances"]["invoice_total_vs_expected"]["high_severity_pct"] = 5

    bad_path = _write_yaml(tmp_path / "bad_variance_order.yaml", data)
    with pytest.raises(ValidationError, match="high_severity_pct"):
        load_policy(bad_path)


@pytest.mark.parametrize(
    ("review_band_low", "accept_at_or_above"),
    [
        (0.90, 0.90),
        (0.95, 0.90),
        (0.0, 0.90),
        (0.75, 1.05),
    ],
)
def test_confidence_band_ordering_and_bounds(
    tmp_path: Path,
    review_band_low: float,
    accept_at_or_above: float,
) -> None:
    """review_band_low >= accept_at_or_above or out-of-range bounds raise ValidationError."""
    data = _base_policy_dict()
    data["confidence"]["review_band_low"] = review_band_low
    data["confidence"]["accept_at_or_above"] = accept_at_or_above

    bad_path = _write_yaml(tmp_path / "bad_confidence.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


@pytest.mark.parametrize("expiry_days", [0, -1, -14])
def test_non_positive_provisional_expiry_days_raises_validation_error(
    tmp_path: Path,
    expiry_days: int,
) -> None:
    """provisional_expiry_days <= 0 raises ValidationError."""
    data = _base_policy_dict()
    data["reservations"]["provisional_expiry_days"] = expiry_days

    bad_path = _write_yaml(tmp_path / "bad_expiry.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


@pytest.mark.parametrize(
    "sku_weight",
    [
        0.50,  # sum = 1.20
        0.10,  # sum = 0.80
        -0.05,  # negative weight
    ],
)
def test_weights_not_summing_to_one_raises_validation_error(
    tmp_path: Path,
    sku_weight: float,
) -> None:
    """po_matching.weights not summing to 1.0 or negative raises ValidationError."""
    data = _base_policy_dict()
    data["po_matching"]["weights"]["sku"] = sku_weight

    bad_path = _write_yaml(tmp_path / "bad_weights.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


@pytest.mark.parametrize("min_score", [0.0, -0.2, 1.01])
def test_min_score_out_of_range_raises_validation_error(
    tmp_path: Path,
    min_score: float,
) -> None:
    """min_score outside (0, 1] raises ValidationError (while 1.0 is accepted)."""
    data = _base_policy_dict()
    data["po_matching"]["min_score"] = min_score

    bad_path = _write_yaml(tmp_path / "bad_min_score.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)

    valid_data = _base_policy_dict()
    valid_data["po_matching"]["min_score"] = 1.0
    assert Policy.model_validate(valid_data).po_matching.min_score == 1.0


@pytest.mark.parametrize(
    ("rule_id", "severity"),
    [
        ("VENDOR_BLOCKED", "warn"),
        ("PO_CANCELLED", "block"),
        ("AMOUNT_VARIANCE", "auto_approve"),
        ("CUSTOM_RULE", 123),
        ("CUSTOM_RULE", "reject"),
    ],
)
def test_invalid_rule_severity_raises_validation_error(
    tmp_path: Path,
    rule_id: str,
    severity: Any,
) -> None:
    """Unknown rule ids and severities other than 'review'/'reject' are rejected."""
    data = _base_policy_dict()
    data["rules"][rule_id] = severity

    bad_path = _write_yaml(tmp_path / "bad_rules.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


@pytest.mark.parametrize(
    "path_keys",
    [
        ("unknown_section",),
        ("confidence", "unknown_key"),
        ("tolerances", "invoice_total_vs_expected", "unknown_key"),
        ("rules", "UNKNOWN_RULE"),
    ],
)
def test_unknown_policy_keys_are_rejected(
    tmp_path: Path,
    path_keys: tuple[str, ...],
) -> None:
    """Unknown keys at any policy level fail loudly instead of being ignored."""
    data = _base_policy_dict()
    target: dict[str, Any] = data
    for key in path_keys[:-1]:
        target = target[key]
    target[path_keys[-1]] = "review"

    bad_path = _write_yaml(tmp_path / "unknown_key.yaml", data)
    with pytest.raises(ValidationError):
        load_policy(bad_path)


def test_extra_valid_rule_severity_is_allowed() -> None:
    """RulesPolicy accepts extra rule overrides when severity is 'review' or 'reject'."""
    data = _base_policy_dict()
    data["rules"]["QTY_EXCEEDS_REMAINING"] = "reject"
    policy = Policy.model_validate(data)
    assert policy.rules.severity_for("QTY_EXCEEDS_REMAINING") == "reject"
    assert policy.rules.severity_for("UNKNOWN_RULE") == "review"


def test_get_active_policy_caches_and_clear_resets(tmp_path: Path) -> None:
    """get_active_policy() caches per resolved path and clear_policy_cache() resets."""
    data_v2 = _base_policy_dict()
    data_v2["policy_version"] = 2
    path_a = _write_yaml(tmp_path / "policy_a.yaml", data_v2)

    data_v4 = _base_policy_dict()
    data_v4["policy_version"] = 4
    path_b = _write_yaml(tmp_path / "policy_b.yaml", data_v4)

    first = get_active_policy(path_a)
    assert first.policy_version == 2

    # Overwrite path_a on disk; cached copy must still be returned.
    data_v3 = _base_policy_dict()
    data_v3["policy_version"] = 3
    _write_yaml(path_a, data_v3)

    second = get_active_policy(path_a)
    assert second is first
    assert second.policy_version == 2

    # A different path reloads its own contents.
    other = get_active_policy(path_b)
    assert other.policy_version == 4

    # Clearing cache forces reload from disk on next access.
    clear_policy_cache()
    reloaded = get_active_policy(path_a)
    assert reloaded is not first
    assert reloaded.policy_version == 3


@pytest.mark.asyncio
async def test_publish_policy_version_and_get_latest() -> None:
    """publish_policy_version stores the active version, is idempotent and rejects drift."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with session_factory() as session:
            assert await get_latest_policy_version(session) is None

            v3_yaml = DEFAULT_POLICY_PATH.read_text(encoding="utf-8")
            row_v3 = await publish_policy_version(session, v3_yaml, created_by="system")
            await session.commit()

            assert row_v3.policy_version == 3
            assert row_v3.content_yaml == v3_yaml
            assert row_v3.created_by == "system"

            # Publishing identical YAML for the same version is idempotent.
            row_v3_again = await publish_policy_version(session, v3_yaml, created_by="system")
            assert row_v3_again.policy_version == 3
            assert row_v3_again.content_yaml == v3_yaml

            # Publishing different YAML with the same policy_version raises ValueError.
            drifted_v3 = _base_policy_dict()
            drifted_v3["reservations"]["provisional_expiry_days"] = 30
            drifted_v3_yaml = yaml.safe_dump(drifted_v3, sort_keys=False)
            with pytest.raises(ValueError, match="already exists with different YAML"):
                await publish_policy_version(session, drifted_v3_yaml, created_by="admin")

            # Publishing a changed policy with a new version creates a new row.
            v4_dict = _base_policy_dict()
            v4_dict["policy_version"] = 4
            v4_dict["reservations"]["provisional_expiry_days"] = 21
            v4_yaml = yaml.safe_dump(v4_dict, sort_keys=False)
            row_v4 = await publish_policy_version(session, v4_yaml, created_by="admin")
            await session.commit()

            assert row_v4.policy_version == 4
            assert row_v4.created_by == "admin"

            versions = list(
                (
                    await session.execute(
                        select(PolicyVersion).order_by(PolicyVersion.policy_version.asc())
                    )
                )
                .scalars()
                .all()
            )
            assert [v.policy_version for v in versions] == [3, 4]

            latest = await get_latest_policy_version(session)
            assert latest is not None
            assert latest.policy_version == 4
            assert latest.reservations.provisional_expiry_days == 21
    finally:
        await engine.dispose()
