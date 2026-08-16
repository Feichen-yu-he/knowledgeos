"""S3-compatible object-storage adapter used for original uploaded documents."""

from __future__ import annotations

import asyncio
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from core.config import Settings, get_settings


class ObjectStorageConfigurationError(RuntimeError):
    """Raised when an object-storage client cannot be safely configured."""


class ObjectStorageError(RuntimeError):
    """Raised when an object-storage operation cannot complete."""


class ObjectStorageClient:
    """Small async facade over boto3 for MinIO and other S3-compatible endpoints."""

    def __init__(self, settings: Settings) -> None:
        access_key = (
            settings.object_storage_access_key.get_secret_value()
            if settings.object_storage_access_key
            else ""
        )
        secret_key = (
            settings.object_storage_secret_key.get_secret_value()
            if settings.object_storage_secret_key
            else ""
        )
        if not access_key or not secret_key:
            raise ObjectStorageConfigurationError(
                "OBJECT_STORAGE_ACCESS_KEY and OBJECT_STORAGE_SECRET_KEY must be configured"
            )

        self.bucket = settings.object_storage_bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.object_storage_endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=settings.object_storage_region,
            use_ssl=settings.object_storage_use_ssl,
            verify=settings.object_storage_tls_verify,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    async def put_bytes(self, *, key: str, content: bytes, content_type: str) -> None:
        """Store one complete validated document body under an immutable versioned key."""
        try:
            await asyncio.to_thread(
                self._client.put_object,
                Bucket=self.bucket,
                Key=key,
                Body=content,
                ContentType=content_type,
            )
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Unable to upload document object") from error

    async def delete_object(self, *, key: str) -> None:
        """Delete an uploaded object; S3 delete is idempotent for absent keys."""
        try:
            await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as error:
            raise ObjectStorageError("Unable to delete document object") from error

    async def object_exists(self, *, key: str) -> bool:
        """Return whether a key exists; mainly useful for integration verification."""
        try:
            await asyncio.to_thread(self._client.head_object, Bucket=self.bucket, Key=key)
        except ClientError as error:
            status_code = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status_code == 404:
                return False
            raise ObjectStorageError("Unable to read document object") from error
        except BotoCoreError as error:
            raise ObjectStorageError("Unable to read document object") from error
        return True


@lru_cache
def get_object_storage_client() -> ObjectStorageClient:
    """Create one process-local S3 client from Settings-managed configuration."""
    return ObjectStorageClient(get_settings())
