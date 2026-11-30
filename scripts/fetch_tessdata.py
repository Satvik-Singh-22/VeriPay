"""Download Tesseract English language data into ``tessdata/``.

Some distributions ship the Tesseract binary without language files. The app
passes ``--tessdata-dir`` to pytesseract, so a project-local copy is enough and
no root access is required.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

DEFAULT_URL = (
    "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata"
)
DEFAULT_DIR = Path(__file__).resolve().parents[1] / "tessdata"
MIN_BYTES = 1_000_000


def fetch(destination: Path = DEFAULT_DIR, url: str = DEFAULT_URL) -> Path:
    """Download ``eng.traineddata`` unless a plausible copy already exists."""
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "eng.traineddata"
    if target.exists() and target.stat().st_size >= MIN_BYTES:
        return target

    temporary = target.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as handle:
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            handle.write(chunk)

    size = temporary.stat().st_size
    if size < MIN_BYTES:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(f"downloaded file is unexpectedly small ({size} bytes)")
    temporary.replace(target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()[:16]
    print(f"wrote {target} ({size} bytes, sha256={digest}…)")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", default=str(DEFAULT_DIR))
    parser.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args(argv)
    try:
        fetch(Path(args.destination), args.url)
    except Exception as exc:  # noqa: BLE001 - CLI reports the failure
        print(f"fetch failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
