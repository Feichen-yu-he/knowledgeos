"""S3-compatible object-storage adapter used for original uploaded documents."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from functools import lru_cache
from typing import TypeVar

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from core.config import Settings, get_settings

OBJECT_CHECKSUM_METADATA_KEY = "knowledgeos-sha256"

_T = TypeVar("_T")


class ObjectStorageConfigurationError(RuntimeError):
    """Raised when an object-storage client cannot be safely configured."""


class ObjectStorageError(RuntimeError):
    """Raised when an object-storage operation cannot complete."""


@dataclass(frozen=True, slots=True)
class StoredObject:
    content_length: int
    etag: str | None
    checksum_sha256: str | None


class ObjectStorageConflictError(ObjectStorageError):
    """The immutable destination already exists or cannot be proven to belong to this write."""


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
        self._operation_timeout_seconds = settings.object_storage_operation_timeout_seconds
        self.operation_timeout_seconds = settings.object_storage_operation_timeout_seconds
        network_timeout_seconds = settings.object_storage_operation_timeout_seconds / 2
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.object_storage_endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=settings.object_storage_region,
            use_ssl=settings.object_storage_use_ssl,
            verify=settings.object_storage_tls_verify,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=network_timeout_seconds,
                read_timeout=network_timeout_seconds,
                retries={"mode": "standard", "total_max_attempts": 1},
            ),
        )

    async def put_bytes(self, *, key: str, content: bytes, content_type: str) -> None:
        """Store one complete validated document body under an immutable versioned key."""
        await self.put_bytes_if_absent(
            key=key,
            content=content,
            content_type=content_type,
            checksum_sha256=hashlib.sha256(content).hexdigest(),
        )

    async def put_bytes_if_absent(
        self,
        *,
        key: str,
        content: bytes,
        content_type: str,
        checksum_sha256: str,
    ) -> StoredObject:
        """Write an object once and verify that the immutable destination is ours."""
        conditional_conflict = False
        try:
            async with asyncio.timeout(self._timeout_seconds()):
                put_task = asyncio.create_task(
                    asyncio.to_thread(
                        self._client.put_object,
                        Bucket=self.bucket,
                        Key=key,
                        Body=content,
                        ContentType=content_type,
                        IfNoneMatch="*",
                        Metadata={OBJECT_CHECKSUM_METADATA_KEY: checksum_sha256},
                    )
                )
                try:
                    await _await_dispatched_thread(put_task)
                except ClientError as error:
                    if not self._is_conditional_conflict(error):
                        raise ObjectStorageError("Unable to upload document object") from None
                    conditional_conflict = True
                except BotoCoreError:
                    raise ObjectStorageError("Unable to upload document object") from None

                stored = await self.stat_object(key=key)
                if stored is None:
                    if conditional_conflict:
                        raise ObjectStorageConflictError(
                            "Document object already exists with different content"
                        )
                    raise ObjectStorageError("Unable to verify document object")
                if not self._matches_write(
                    stored, content_length=len(content), checksum_sha256=checksum_sha256
                ):
                    raise ObjectStorageConflictError(
                        "Document object already exists with different content"
                    )
                return stored
        except TimeoutError:
            raise ObjectStorageError("Unable to upload document object") from None

    async def stat_object(self, *, key: str) -> StoredObject | None:
        """Read object identity, returning None only when the provider confirms a 404."""
        head_task = asyncio.create_task(
            asyncio.to_thread(self._client.head_object, Bucket=self.bucket, Key=key)
        )
        try:
            response = await _await_dispatched_thread(head_task)
        except ClientError as error:
            if self._status_code(error) == 404:
                return None
            raise ObjectStorageError("Unable to read document object") from None
        except BotoCoreError:
            raise ObjectStorageError("Unable to read document object") from None
        except TimeoutError:
            raise ObjectStorageError("Unable to read document object") from None

        content_length = response.get("ContentLength")
        if (
            isinstance(content_length, bool)
            or not isinstance(content_length, int)
            or content_length < 0
        ):
            raise ObjectStorageError("Unable to read document object") from None

        metadata = {
            str(name).lower(): str(value)
            for name, value in (response.get("Metadata") or {}).items()
        }
        etag = response.get("ETag")
        normalized_etag = str(etag).strip().strip('"') if etag is not None else None
        return StoredObject(
            content_length=content_length,
            etag=normalized_etag,
            checksum_sha256=metadata.get(OBJECT_CHECKSUM_METADATA_KEY),
        )

    async def delete_object(self, *, key: str) -> None:
        """Delete an uploaded object; S3 delete is idempotent for absent keys."""
        delete_task = asyncio.create_task(
            asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)
        )
        try:
            await _await_dispatched_thread(delete_task)
        except (BotoCoreError, ClientError, TimeoutError):
            raise ObjectStorageError("Unable to delete document object") from None

    async def object_exists(self, *, key: str) -> bool:
        """Return whether a key exists; mainly useful for integration verification."""
        return await self.stat_object(key=key) is not None

    def _timeout_seconds(self) -> float:
        return getattr(
            self,
            "_operation_timeout_seconds",
            getattr(self, "operation_timeout_seconds", 10.0),
        )

    @staticmethod
    def _status_code(error: ClientError) -> int | None:
        status_code = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        try:
            return int(status_code) if status_code is not None else None
        except (TypeError, ValueError):
            return None

    @classmethod
    def _is_conditional_conflict(cls, error: ClientError) -> bool:
        if cls._status_code(error) in {409, 412}:
            return True
        error_code = error.response.get("Error", {}).get("Code")
        return error_code in {"409", "412", "ConditionalRequestConflict", "PreconditionFailed"}

    @staticmethod
    def _matches_write(stored: StoredObject, *, content_length: int, checksum_sha256: str) -> bool:
        return stored.content_length == content_length and stored.checksum_sha256 == checksum_sha256


async def _await_dispatched_thread(task: asyncio.Task[_T]) -> _T:
    """Delay caller cancellation until a dispatched synchronous operation terminates."""
    outer_cancellation: asyncio.CancelledError | None = None
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError as cancellation:
            current = asyncio.current_task()
            if current is None or not current.cancelling():
                raise
            if outer_cancellation is None:
                outer_cancellation = cancellation
            current.uncancel()
        except Exception as cause:
            if outer_cancellation is not None:
                raise outer_cancellation from cause
            raise
    if outer_cancellation is not None:
        raise outer_cancellation
    return result


@lru_cache
def get_object_storage_client() -> ObjectStorageClient:
    """Create one process-local S3 client from Settings-managed configuration."""
    return ObjectStorageClient(get_settings())
