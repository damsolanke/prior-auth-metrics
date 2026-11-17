"""Blob Storage access through the Function App's managed identity."""

from __future__ import annotations

from typing import Any, Protocol


class BlobStore(Protocol):
    def list_names(self, container: str) -> list[str]: ...

    def read(self, container: str, name: str) -> bytes: ...

    def size(self, container: str, name: str) -> int: ...

    def write(
        self,
        container: str,
        name: str,
        data: bytes,
        content_type: str,
        cache_control: str | None = None,
        content_disposition: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None: ...

    def delete(self, container: str, name: str) -> None: ...


class AzureBlobStore:
    """Thin wrapper over ``BlobServiceClient`` so the pipeline can be tested with a fake."""

    def __init__(self, service):
        self.service = service

    @classmethod
    def from_endpoint(cls, endpoint: str, credential: Any = None) -> AzureBlobStore:
        from azure.storage.blob import BlobServiceClient

        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        return cls(BlobServiceClient(account_url=endpoint, credential=credential))

    def list_names(self, container: str) -> list[str]:
        client = self.service.get_container_client(container)
        return sorted(blob.name for blob in client.list_blobs())

    def read(self, container: str, name: str) -> bytes:
        return self.service.get_blob_client(container, name).download_blob().readall()

    def size(self, container: str, name: str) -> int:
        return int(self.service.get_blob_client(container, name).get_blob_properties().size)

    def write(
        self,
        container: str,
        name: str,
        data: bytes,
        content_type: str,
        cache_control: str | None = None,
        content_disposition: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None:
        from azure.storage.blob import ContentSettings

        settings = ContentSettings(
            content_type=content_type, cache_control=cache_control, content_disposition=content_disposition
        )
        self.service.get_blob_client(container, name).upload_blob(
            data, overwrite=True, content_settings=settings, metadata=metadata or None
        )

    def delete(self, container: str, name: str) -> None:
        self.service.get_blob_client(container, name).delete_blob(delete_snapshots="include")
