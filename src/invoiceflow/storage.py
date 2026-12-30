"""Files are stored under the hash of their content, so storing one twice is harmless."""

import hashlib
import os
import tempfile
from pathlib import Path

SIGNATURES = {b"%PDF-": ".pdf", b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}


def detect(data: bytes) -> str | None:
    """Trust the content, not the file name or the browser's content type."""
    return next((s for magic, s in SIGNATURES.items() if data.startswith(magic)), None)


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def path(self, sha256: str, suffix: str) -> Path:
        return self.root / f"{sha256}{suffix}"

    def save(self, data: bytes, suffix: str) -> str:
        """Write to a temporary file, then rename, so a crash never leaves half a file."""
        sha256 = hashlib.sha256(data).hexdigest()
        target = self.path(sha256, suffix)
        if not target.exists():
            handle, temporary = tempfile.mkstemp(dir=self.root)
            try:
                with os.fdopen(handle, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, target)
            except BaseException:
                Path(temporary).unlink(missing_ok=True)
                raise
        return sha256
