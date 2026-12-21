"""Local filesystem storage provider for development and automated tests only."""

from pathlib import Path

from backend.documind.core.exceptions import BadRequestError, NotFoundError
from backend.documind.storage.base import FileStorageProvider


class LocalFileStorage(FileStorageProvider):
    """Stores files under UUID keys inside ``base_dir`` with strict traversal guards."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, storage_key: str) -> Path:
        if not storage_key or storage_key.startswith(("/", "\\")):
            raise BadRequestError("Invalid storage key.")
        candidate = (self.base_dir / storage_key).resolve()
        if not candidate.is_relative_to(self.base_dir):
            raise BadRequestError("Storage path escapes allowed root directory.")
        return candidate

    def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
    ) -> None:
        target = self._resolve_safe_path(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def download(self, *, storage_key: str) -> bytes:
        target = self._resolve_safe_path(storage_key)
        if not target.is_file():
            raise NotFoundError("Stored document file was not found.")
        return target.read_bytes()

    def delete(self, *, storage_key: str) -> bool:
        target = self._resolve_safe_path(storage_key)
        if not target.exists():
            return True
        target.unlink()
        # Clean up empty parent UUID directories tidily (never remove base_dir).
        parent = target.parent
        while parent != self.base_dir:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        return True

    def exists(self, *, storage_key: str) -> bool:
        target = self._resolve_safe_path(storage_key)
        return target.is_file()
