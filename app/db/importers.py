"""CSV and Excel importers for synthetic reference data (T0.5).

The importers are idempotent: rows are matched on their natural/primary key and
updated in place. Rows that fail validation are reported in the returned
``ImportReport`` instead of being silently dropped.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import POLine, PurchaseOrder, Vendor, VendorAlias

Outcome = Literal["inserted", "updated", "unchanged"]

VENDOR_COLUMNS: tuple[str, ...] = (
    "vendor_id",
    "legal_name",
    "tax_id",
    "status",
    "allowed_currencies",
    "payment_terms",
    "bank_account_hash",
)
VENDOR_ALIAS_COLUMNS: tuple[str, ...] = ("alias_normalised", "vendor_id")
PURCHASE_ORDER_COLUMNS: tuple[str, ...] = (
    "po_number",
    "vendor_id",
    "po_date",
    "status",
    "currency",
    "tax_basis",
    "total_value",
)
PO_LINE_COLUMNS: tuple[str, ...] = (
    "po_line_id",
    "po_number",
    "sku",
    "description",
    "ordered_qty",
    "unit",
    "unit_price",
    "tax_rate",
)

DATASET_COLUMNS: dict[str, tuple[str, ...]] = {
    "vendors": VENDOR_COLUMNS,
    "vendor_aliases": VENDOR_ALIAS_COLUMNS,
    "purchase_orders": PURCHASE_ORDER_COLUMNS,
    "po_lines": PO_LINE_COLUMNS,
}
DATASET_FILES: dict[str, str] = {
    "vendors": "vendors.csv",
    "vendor_aliases": "vendor_aliases.csv",
    "purchase_orders": "purchase_orders.csv",
    "po_lines": "po_lines.csv",
}
EXCEL_SHEETS: dict[str, str] = {
    "vendors": "vendors",
    "vendor_aliases": "vendor_aliases",
    "purchase_orders": "purchase_orders",
    "po_lines": "po_lines",
}

_VENDOR_STATUSES = {"approved", "pending", "blocked"}
_PO_STATUSES = {"open", "closed", "cancelled"}
_TAX_BASES = {"inclusive", "exclusive"}


class ImportFormatError(ValueError):
    """Raised when a source file, sheet, or header is structurally invalid."""


class _RowValidationError(ValueError):
    """Internal per-row validation failure."""


@dataclass(frozen=True)
class RowError:
    """A rejected source row with enough context to fix the input."""

    dataset: str
    row_number: int
    message: str

    def __str__(self) -> str:
        return f"{self.dataset} row {self.row_number}: {self.message}"


@dataclass
class ImportReport:
    """Aggregate result of one or more import runs."""

    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    errors: list[RowError] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def record(self, outcome: Outcome) -> None:
        setattr(self, outcome, getattr(self, outcome) + 1)

    def add_error(self, dataset: str, row_number: int, message: str) -> None:
        self.errors.append(RowError(dataset=dataset, row_number=row_number, message=message))

    def extend(self, other: ImportReport) -> None:
        self.inserted += other.inserted
        self.updated += other.updated
        self.unchanged += other.unchanged
        self.errors.extend(other.errors)

    def summary(self) -> str:
        return (
            f"inserted={self.inserted} updated={self.updated} "
            f"unchanged={self.unchanged} errors={len(self.errors)}"
        )


def _required(row: dict[str, str], key: str) -> str:
    value = row.get(key, "").strip()
    if not value:
        raise _RowValidationError(f"{key} is required")
    return value


def _optional(row: dict[str, str], key: str) -> str | None:
    value = row.get(key, "").strip()
    return value or None


def _enum(value: str, allowed: set[str], field_name: str) -> str:
    if value not in allowed:
        options = ", ".join(sorted(allowed))
        raise _RowValidationError(f"{field_name} must be one of {options}; got {value!r}")
    return value


def _decimal(value: str, field_name: str, *, minimum: Decimal | None = None) -> Decimal:
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise _RowValidationError(f"{field_name} is not a valid number: {value!r}") from exc
    if not parsed.is_finite():
        raise _RowValidationError(f"{field_name} must be finite: {value!r}")
    if minimum is not None and parsed < minimum:
        raise _RowValidationError(f"{field_name} must be >= {minimum}; got {value!r}")
    return parsed


def _date(value: str, field_name: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise _RowValidationError(
            f"{field_name} must be an ISO date (YYYY-MM-DD); got {value!r}"
        ) from exc


def _currency(value: str, field_name: str) -> str:
    normalised = value.upper()
    if len(normalised) != 3 or not normalised.isalpha():
        raise _RowValidationError(f"{field_name} must be a 3-letter currency code; got {value!r}")
    return normalised


def _currency_list(value: str) -> list[str]:
    parts = [part.strip().upper() for part in value.replace(";", "|").split("|") if part.strip()]
    if not parts:
        raise _RowValidationError("allowed_currencies must contain at least one currency code")
    for part in parts:
        if len(part) != 3 or not part.isalpha():
            raise _RowValidationError(
                f"allowed_currencies contains an invalid code: {part!r}"
            )
    return parts


def _apply(instance: Any, values: dict[str, Any]) -> Outcome:
    changed = False
    for key, value in values.items():
        if getattr(instance, key) != value:
            setattr(instance, key, value)
            changed = True
    return "updated" if changed else "unchanged"


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return format(value, "f")
    return str(value).strip()


def _rows_from_csv(path: Path, columns: tuple[str, ...]) -> list[tuple[int, dict[str, str]]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        fieldnames = reader.fieldnames
        if fieldnames is None:
            raise ImportFormatError(f"{path.name}: file has no header row")
        if len(fieldnames) != len(set(fieldnames)):
            raise ImportFormatError(f"{path.name}: duplicate column names in header")
        missing = [column for column in columns if column not in fieldnames]
        if missing:
            raise ImportFormatError(
                f"{path.name}: missing required column(s): {', '.join(missing)}"
            )

        rows: list[tuple[int, dict[str, str]]] = []
        for row_number, raw_row in enumerate(reader, start=2):
            row = {
                column: (raw_row.get(column) or "").strip()
                for column in columns
            }
            if any(row.values()):
                rows.append((row_number, row))
        return rows


def _rows_from_sheet(
    sheet: Any,
    sheet_name: str,
    columns: tuple[str, ...],
) -> list[tuple[int, dict[str, str]]]:
    iterator = sheet.iter_rows(values_only=True)
    try:
        header = next(iterator)
    except StopIteration as exc:
        raise ImportFormatError(f"sheet {sheet_name!r}: no header row") from exc

    fieldnames = [_cell_text(cell) for cell in header]
    if len(fieldnames) != len(set(fieldnames)):
        raise ImportFormatError(f"sheet {sheet_name!r}: duplicate column names in header")
    missing = [column for column in columns if column not in fieldnames]
    if missing:
        raise ImportFormatError(
            f"sheet {sheet_name!r}: missing required column(s): {', '.join(missing)}"
        )

    rows: list[tuple[int, dict[str, str]]] = []
    for row_number, values in enumerate(iterator, start=2):
        if values is None:
            continue
        cells = [_cell_text(value) for value in values]
        row = {
            column: cells[index] if index < len(cells) else ""
            for index, column in enumerate(fieldnames)
            if column in columns
        }
        if any(row.values()):
            rows.append((row_number, row))
    return rows


def _read_excel_datasets(path: Path) -> dict[str, list[tuple[int, dict[str, str]]]]:
    workbook = load_workbook(filename=path, read_only=True, data_only=True)
    try:
        datasets: dict[str, list[tuple[int, dict[str, str]]]] = {}
        for dataset, sheet_name in EXCEL_SHEETS.items():
            if sheet_name not in workbook.sheetnames:
                raise ImportFormatError(f"{path.name}: missing sheet {sheet_name!r}")
            datasets[dataset] = _rows_from_sheet(
                workbook[sheet_name],
                sheet_name,
                DATASET_COLUMNS[dataset],
            )
        return datasets
    finally:
        workbook.close()


async def _import_vendors(
    session: AsyncSession,
    rows: list[tuple[int, dict[str, str]]],
    report: ImportReport,
) -> None:
    seen: set[str] = set()
    for row_number, row in rows:
        try:
            vendor_id = _required(row, "vendor_id")
            if vendor_id in seen:
                raise _RowValidationError(f"duplicate vendor_id {vendor_id!r} in file")
            seen.add(vendor_id)

            values: dict[str, Any] = {
                "legal_name": _required(row, "legal_name"),
                "tax_id": _optional(row, "tax_id"),
                "status": _enum(_required(row, "status"), _VENDOR_STATUSES, "status"),
                "allowed_currencies": _currency_list(_required(row, "allowed_currencies")),
                "payment_terms": _optional(row, "payment_terms"),
                "bank_account_hash": _optional(row, "bank_account_hash"),
            }
            existing = await session.get(Vendor, vendor_id)
            if existing is None:
                session.add(Vendor(vendor_id=vendor_id, **values))
                report.record("inserted")
            else:
                report.record(_apply(existing, values))
        except _RowValidationError as exc:
            report.add_error("vendors", row_number, str(exc))
    await session.flush()


async def _import_vendor_aliases(
    session: AsyncSession,
    rows: list[tuple[int, dict[str, str]]],
    report: ImportReport,
) -> None:
    seen: set[str] = set()
    for row_number, row in rows:
        try:
            alias = _required(row, "alias_normalised")
            if alias in seen:
                raise _RowValidationError(f"duplicate alias_normalised {alias!r} in file")
            seen.add(alias)

            vendor_id = _required(row, "vendor_id")
            if await session.get(Vendor, vendor_id) is None:
                raise _RowValidationError(f"vendor_id {vendor_id!r} does not exist")

            stmt = select(VendorAlias).where(VendorAlias.alias_normalised == alias)
            existing = (await session.execute(stmt)).scalar_one_or_none()
            if existing is None:
                session.add(VendorAlias(alias_normalised=alias, vendor_id=vendor_id))
                report.record("inserted")
            else:
                report.record(_apply(existing, {"vendor_id": vendor_id}))
        except _RowValidationError as exc:
            report.add_error("vendor_aliases", row_number, str(exc))
    await session.flush()


async def _import_purchase_orders(
    session: AsyncSession,
    rows: list[tuple[int, dict[str, str]]],
    report: ImportReport,
) -> None:
    seen: set[str] = set()
    for row_number, row in rows:
        try:
            po_number = _required(row, "po_number")
            if po_number in seen:
                raise _RowValidationError(f"duplicate po_number {po_number!r} in file")
            seen.add(po_number)

            vendor_id = _required(row, "vendor_id")
            if await session.get(Vendor, vendor_id) is None:
                raise _RowValidationError(f"vendor_id {vendor_id!r} does not exist")

            values: dict[str, Any] = {
                "vendor_id": vendor_id,
                "po_date": _date(_optional(row, "po_date") or "", "po_date"),
                "status": _enum(_required(row, "status"), _PO_STATUSES, "status"),
                "currency": _currency(_required(row, "currency"), "currency"),
                "tax_basis": _enum(_required(row, "tax_basis"), _TAX_BASES, "tax_basis"),
                "total_value": _decimal(
                    _required(row, "total_value"), "total_value", minimum=Decimal(0)
                ),
            }
            existing = await session.get(PurchaseOrder, po_number)
            if existing is None:
                session.add(PurchaseOrder(po_number=po_number, **values))
                report.record("inserted")
            else:
                report.record(_apply(existing, values))
        except _RowValidationError as exc:
            report.add_error("purchase_orders", row_number, str(exc))
    await session.flush()


async def _import_po_lines(
    session: AsyncSession,
    rows: list[tuple[int, dict[str, str]]],
    report: ImportReport,
) -> None:
    seen: set[str] = set()
    for row_number, row in rows:
        try:
            po_line_id = _required(row, "po_line_id")
            if po_line_id in seen:
                raise _RowValidationError(f"duplicate po_line_id {po_line_id!r} in file")
            seen.add(po_line_id)

            po_number = _required(row, "po_number")
            if await session.get(PurchaseOrder, po_number) is None:
                raise _RowValidationError(f"po_number {po_number!r} does not exist")

            values: dict[str, Any] = {
                "po_number": po_number,
                "sku": _optional(row, "sku"),
                "description": _optional(row, "description"),
                "ordered_qty": _decimal(
                    _required(row, "ordered_qty"), "ordered_qty", minimum=Decimal(0)
                ),
                "unit": _optional(row, "unit"),
                "unit_price": _decimal(
                    _required(row, "unit_price"), "unit_price", minimum=Decimal(0)
                ),
                "tax_rate": _decimal(
                    _required(row, "tax_rate"), "tax_rate", minimum=Decimal(0)
                ),
            }
            existing = await session.get(POLine, po_line_id)
            if existing is None:
                session.add(POLine(po_line_id=po_line_id, **values))
                report.record("inserted")
            else:
                report.record(_apply(existing, values))
        except _RowValidationError as exc:
            report.add_error("po_lines", row_number, str(exc))
    await session.flush()


async def _import_datasets(
    session: AsyncSession,
    datasets: dict[str, list[tuple[int, dict[str, str]]]],
) -> ImportReport:
    report = ImportReport()
    await _import_vendors(session, datasets["vendors"], report)
    await _import_vendor_aliases(session, datasets["vendor_aliases"], report)
    await _import_purchase_orders(session, datasets["purchase_orders"], report)
    await _import_po_lines(session, datasets["po_lines"], report)
    return report


async def import_vendors_csv(session: AsyncSession, path: Path) -> ImportReport:
    """Import vendors from a CSV file, reporting invalid rows."""
    report = ImportReport()
    await _import_vendors(session, _rows_from_csv(path, VENDOR_COLUMNS), report)
    return report


async def import_vendor_aliases_csv(session: AsyncSession, path: Path) -> ImportReport:
    """Import vendor aliases from a CSV file, reporting invalid rows."""
    report = ImportReport()
    await _import_vendor_aliases(session, _rows_from_csv(path, VENDOR_ALIAS_COLUMNS), report)
    return report


async def import_purchase_orders_csv(session: AsyncSession, path: Path) -> ImportReport:
    """Import purchase orders from a CSV file, reporting invalid rows."""
    report = ImportReport()
    await _import_purchase_orders(
        session, _rows_from_csv(path, PURCHASE_ORDER_COLUMNS), report
    )
    return report


async def import_po_lines_csv(session: AsyncSession, path: Path) -> ImportReport:
    """Import PO lines from a CSV file, reporting invalid rows."""
    report = ImportReport()
    await _import_po_lines(session, _rows_from_csv(path, PO_LINE_COLUMNS), report)
    return report


async def import_reference_csv(
    session: AsyncSession,
    directory: Path = Path("fixtures/reference"),
) -> ImportReport:
    """Import all four reference datasets from a directory of CSV files.

    All headers are validated before any rows are written, so a malformed file
    cannot leave a partially imported dataset behind.
    """
    datasets: dict[str, list[tuple[int, dict[str, str]]]] = {}
    for dataset, filename in DATASET_FILES.items():
        path = directory / filename
        if not path.exists():
            raise ImportFormatError(f"missing reference file: {path}")
        datasets[dataset] = _rows_from_csv(path, DATASET_COLUMNS[dataset])
    return await _import_datasets(session, datasets)


async def import_reference_excel(
    session: AsyncSession,
    path: Path,
) -> ImportReport:
    """Import all four reference datasets from an Excel workbook.

    The workbook must contain sheets named ``vendors``, ``vendor_aliases``,
    ``purchase_orders`` and ``po_lines``.
    """
    if not path.exists():
        raise ImportFormatError(f"missing reference workbook: {path}")
    return await _import_datasets(session, _read_excel_datasets(path))


__all__ = [
    "DATASET_COLUMNS",
    "DATASET_FILES",
    "EXCEL_SHEETS",
    "ImportFormatError",
    "ImportReport",
    "RowError",
    "import_po_lines_csv",
    "import_purchase_orders_csv",
    "import_reference_csv",
    "import_reference_excel",
    "import_vendor_aliases_csv",
    "import_vendors_csv",
]
