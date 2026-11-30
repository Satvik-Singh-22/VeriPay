"""Local file storage for uploaded invoice PDFs.

The original bytes are written unmodified. Writes are atomic (temp file in the
destination directory followed by ``os.replace``) so a crash cannot leave a
half-written invoice behind.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from app.db.session import settings

ORIGINAL_FILENAME = "original.pdf"


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase hex SHA-256 digest of *data*."""
    return hashlib.sha256(data).hexdigest()


def storage_root(base: Path | None = None) -> Path:
    """Return the configured storage root, creating it if necessary."""
    root = Path(base) if base is not None else Path(settings.storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def store_original(data: bytes, invoice_id: str, base: Path | None = None) -> Path:
    """Store an accepted upload under ``<root>/invoices/<invoice_id>/original.pdf``."""
    destination = storage_root(base) / "invoices" / invoice_id / ORIGINAL_FILENAME
    _atomic_write(destination, data)
    return destination


def store_rejected(data: bytes, sha256: str, base: Path | None = None) -> Path:
    """Preserve a rejected upload under ``<root>/rejected/<sha256>.pdf``."""
    destination = storage_root(base) / "rejected" / f"{sha256}.pdf"
    _atomic_write(destination, data)
    return destination


def read_bytes(path: Path) -> bytes:
    """Read a stored file."""
    return Path(path).read_bytes()


__all__ = [
    "ORIGINAL_FILENAME",
    "read_bytes",
    "sha256_bytes",
    "storage_root",
    "store_original",
    "store_rejected",
]
