"""Abstract file storage contract and provider factory."""

import uuid
from abc import ABC, abstractmethod

from backend.documind.core.config import Settings
from backend.documind.core.constants import StorageProviderType


def build_storage_key(
    *,
    user_id: uuid.UUID,
    document_id: uuid.UUID,
    extension: str,
) -> str:
    """Generate a traversal-proof, user-isolated UUID object key.

    Never embeds the user's original filename inside the storage path.
    """
    ext = extension.lower() if extension.startswith(".") else f".{extension.lower()}"
    return f"users/{user_id}/documents/{document_id}/original{ext}"


class FileStorageProvider(ABC):
    """Contract for private document storage backends."""

    @abstractmethod
    def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
    ) -> None:
        """Persist raw bytes at ``storage_key``."""

    @abstractmethod
    def download(self, *, storage_key: str) -> bytes:
        """Return raw file bytes stored at ``storage_key``."""

    @abstractmethod
    def delete(self, *, storage_key: str) -> bool:
        """Delete object at ``storage_key``. Returns True if deleted or already absent."""

    @abstractmethod
    def exists(self, *, storage_key: str) -> bool:
        """Return True if an object exists at ``storage_key``."""


def create_storage_provider(settings: Settings) -> FileStorageProvider:
    """Instantiate configured storage backend (Supabase in prod, local in dev/test)."""
    if settings.storage_provider == StorageProviderType.SUPABASE:
        from backend.documind.storage.supabase_storage import SupabaseStorage

        if not settings.supabase_url or not settings.supabase_service_role_key:
            raise ValueError("Supabase storage credentials are not configured.")
        return SupabaseStorage(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key.get_secret_value(),
            bucket=settings.supabase_storage_bucket,
        )

    from backend.documind.storage.local_storage import LocalFileStorage

    return LocalFileStorage(base_dir=settings.local_storage_dir)
