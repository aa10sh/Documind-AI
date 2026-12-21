"""Private Supabase Storage REST provider (server-side service-role key only)."""

import httpx

from backend.documind.core.exceptions import ExternalServiceError, NotFoundError
from backend.documind.core.logging import logger
from backend.documind.storage.base import FileStorageProvider


class SupabaseStorage(FileStorageProvider):
    """Interacts with a private Supabase Storage bucket over HTTPS via httpx.

    Never exposes the service-role key or direct bucket URLs to the frontend.
    """

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        bucket: str,
        timeout_seconds: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = supabase_url.rstrip("/")
        self.bucket = bucket
        self._service_role_key = service_role_key
        self._timeout = timeout_seconds
        self._client = client

    def _headers(self, *, content_type: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._service_role_key}",
            "apikey": self._service_role_key,
        }
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _object_url(self, storage_key: str) -> str:
        clean_key = storage_key.lstrip("/")
        return f"{self.base_url}/storage/v1/object/{self.bucket}/{clean_key}"

    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        if self._client is not None:
            return self._client.request(method, url, timeout=self._timeout, **kwargs)
        with httpx.Client(timeout=self._timeout) as client:
            return client.request(method, url, **kwargs)

    def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
    ) -> None:
        headers = self._headers(content_type=content_type)
        headers["x-upsert"] = "false"
        try:
            response = self._request(
                "POST",
                self._object_url(storage_key),
                headers=headers,
                content=data,
            )
        except httpx.HTTPError as exc:
            logger.error(f"Supabase upload transport error: {type(exc).__name__}")
            raise ExternalServiceError("Failed to upload file to cloud storage.") from exc

        if response.status_code not in {200, 201}:
            logger.error(
                f"Supabase upload failed with status {response.status_code} "
                f"(key={storage_key})"
            )
            raise ExternalServiceError("Cloud storage rejected the file upload.")

    def download(self, *, storage_key: str) -> bytes:
        try:
            response = self._request(
                "GET",
                self._object_url(storage_key),
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.error(f"Supabase download transport error: {type(exc).__name__}")
            raise ExternalServiceError("Failed to download file from cloud storage.") from exc

        if response.status_code == 404:
            raise NotFoundError("Stored document file was not found.")
        if response.status_code != 200:
            logger.error(
                f"Supabase download failed with status {response.status_code} "
                f"(key={storage_key})"
            )
            raise ExternalServiceError("Failed to retrieve document from cloud storage.")
        return response.content

    def delete(self, *, storage_key: str) -> bool:
        try:
            response = self._request(
                "DELETE",
                self._object_url(storage_key),
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.error(f"Supabase delete transport error: {type(exc).__name__}")
            raise ExternalServiceError("Failed to delete file from cloud storage.") from exc

        if response.status_code in {200, 204, 404}:
            return True
        logger.error(
            f"Supabase delete failed with status {response.status_code} "
            f"(key={storage_key})"
        )
        raise ExternalServiceError("Cloud storage failed to delete the file.")

    def exists(self, *, storage_key: str) -> bool:
        try:
            response = self._request(
                "HEAD",
                self._object_url(storage_key),
                headers=self._headers(),
            )
        except httpx.HTTPError as exc:
            logger.error(f"Supabase exists check transport error: {type(exc).__name__}")
            raise ExternalServiceError("Failed to check file existence in cloud storage.") from exc

        return response.status_code == 200
