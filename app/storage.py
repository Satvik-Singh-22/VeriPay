"""Local file storage for uploaded invoice PDFs.

The original bytes are written atomically (temp file in the destination
directory followed by ``os.replace``) so a crash cannot leave a half-written
invoice behind. Files are always ``0o600``.

When ``STORAGE_ENCRYPTION_KEY`` is configured the bytes are encrypted at rest
with Fernet from the optional ``cryptography`` package. Encryption is opt-in so
the demo runs without extra dependencies; setting a key without the package is
a hard error rather than silently storing plaintext.
"""

from __future__ import annotations

import functools
import hashlib
import os
import tempfile
from pathlib import Path

from app.db.session import settings

ORIGINAL_FILENAME = "original.pdf"
_ENCRYPTION_MARKER = b"VERIPAY-ENCv1\n"


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase hex SHA-256 digest of *data*."""
    return hashlib.sha256(data).hexdigest()


def storage_root(base: Path | None = None) -> Path:
    """Return the configured storage root, creating it if necessary."""
    root = Path(base) if base is not None else Path(settings.storage_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root


@functools.lru_cache(maxsize=4)
def _fernet_for(key: str) -> object:
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise RuntimeError(
            "STORAGE_ENCRYPTION_KEY is set but the optional 'cryptography' "
            "package is not installed; install it or unset the key"
        ) from exc
    return Fernet(key.encode("utf-8"))


def _cipher() -> object | None:
    key = settings.storage_encryption_key
    if not key:
        return None
    return _fernet_for(key)


def _encode(data: bytes) -> bytes:
    cipher = _cipher()
    if cipher is None:
        return data
    encrypted = cipher.encrypt(data)  # type: ignore[attr-defined]
    return _ENCRYPTION_MARKER + bytes(encrypted)


def _decode(data: bytes) -> bytes:
    if not data.startswith(_ENCRYPTION_MARKER):
        return data
    cipher = _cipher()
    if cipher is None:
        raise RuntimeError(
            "stored file is encrypted but STORAGE_ENCRYPTION_KEY is not configured"
        )
    try:
        decrypted = cipher.decrypt(data[len(_ENCRYPTION_MARKER) :])  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - surface a clear storage error only
        raise RuntimeError("stored file could not be decrypted with the configured key") from exc
    return bytes(decrypted)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _encode(data)
    fd, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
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
    """Read a stored file, decrypting it when necessary."""
    return _decode(Path(path).read_bytes())


__all__ = [
    "ORIGINAL_FILENAME",
    "read_bytes",
    "sha256_bytes",
    "storage_root",
    "store_original",
    "store_rejected",
]
