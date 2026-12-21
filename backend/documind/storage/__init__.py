"""File storage abstraction for local dev and private Supabase Storage."""

from backend.documind.storage.base import FileStorageProvider, create_storage_provider
from backend.documind.storage.local_storage import LocalFileStorage
from backend.documind.storage.supabase_storage import SupabaseStorage

__all__ = [
    "FileStorageProvider",
    "LocalFileStorage",
    "SupabaseStorage",
    "create_storage_provider",
]
