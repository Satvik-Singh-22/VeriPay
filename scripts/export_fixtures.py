"""Write every generated fixture PDF to a directory for manual demos.

Usage::

    python -m scripts.export_fixtures --output var/demo
"""

from __future__ import annotations

import argparse
from pathlib import Path

from tests.support import fixtures


def export(output: Path) -> list[Path]:
    """Write all spec and corpus documents, returning the written paths."""
    written: list[Path] = []
    output.mkdir(parents=True, exist_ok=True)
    for fixture_id, builders in fixtures.FIXTURE_BUILDERS.items():
        names = fixtures.FIXTURE_DOCUMENT_NAMES[fixture_id]
        for name, builder in zip(names, builders, strict=True):
            path = output / name
            path.write_bytes(builder())
            written.append(path)
    for fixture_id, builders in fixtures.CORPUS_BUILDERS.items():
        names = fixtures.CORPUS_DOCUMENT_NAMES[fixture_id]
        for name, builder in zip(names, builders, strict=True):
            path = output / name
            path.write_bytes(builder())
            written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("var/demo"))
    args = parser.parse_args(argv)
    paths = export(args.output)
    print(f"wrote {len(paths)} PDFs to {args.output}")
    for path in paths:
        print(path.name)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
