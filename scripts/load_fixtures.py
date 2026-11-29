"""Load the synthetic vendor, PO and PO-line reference data into the database."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from app.db.importers import (
    ImportFormatError,
    ImportReport,
    import_reference_csv,
    import_reference_excel,
)
from app.db.session import AsyncSessionLocal, engine

DEFAULT_SOURCE = Path(__file__).resolve().parents[1] / "fixtures" / "reference"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        default=str(DEFAULT_SOURCE),
        help="Directory containing the four reference CSV files (default: fixtures/reference)",
    )
    parser.add_argument(
        "--excel",
        default=None,
        help="Import from an Excel workbook instead of CSV; sheets are vendors, "
        "vendor_aliases, purchase_orders and po_lines",
    )
    return parser


async def _load(source: Path, excel: Path | None) -> ImportReport:
    async with AsyncSessionLocal() as session:
        if excel is not None:
            report = await import_reference_excel(session, excel)
        else:
            report = await import_reference_csv(session, source)
        await session.commit()
    return report


async def _main() -> int:
    args = _build_parser().parse_args()
    excel = Path(args.excel) if args.excel else None
    try:
        report = await _load(Path(args.source), excel)
    except ImportFormatError as exc:
        print(f"Import failed: {exc}")
        return 2
    finally:
        await engine.dispose()

    print(report.summary())
    for error in report.errors:
        print(f"ERROR {error}")
    return 0 if report.ok else 1


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
