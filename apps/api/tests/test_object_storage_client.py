from __future__ import annotations

import asyncio
import threading
import traceback

import pytest
from botocore.exceptions import ClientError

from clients.object_storage import (
    OBJECT_CHECKSUM_METADATA_KEY,
    ObjectStorageClient,
    ObjectStorageConflictError,
    ObjectStorageError,
    StoredObject,
)


def _client_error(status_code: int, message: str = "provider failure") -> ClientError:
    return ClientError(
        {
            "Error": {"Code": str(status_code), "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status_code},
        },
        "put_object",
    )


class RecordingBotoClient:
    def __init__(self) -> None:
        self.put_calls: list[dict[str, object]] = []
        self.head_calls: list[dict[str, object]] = []
        self.put_error: Exception | None = None
        self.head_error: Exception | None = None
        self.head_response: dict[str, object] = {
            "ContentLength": 4,
            "ETag": '"etag-1"',
            "Metadata": {
                "KnowledgeOS-SHA256": (
                    "230d8358dc8e8890b4c58deeb62912ee2f20357ae92a5cc861b98e68fe31acb5"
                )
            },
        }

    def put_object(self, **kwargs: object) -> dict[str, object]:
        self.put_calls.append(kwargs)
        if self.put_error:
            raise self.put_error
        return {}

    def head_object(self, **kwargs: object) -> dict[str, object]:
        self.head_calls.append(kwargs)
        if self.head_error:
            raise self.head_error
        return self.head_response

    def delete_object(self, **kwargs: object) -> dict[str, object]:
        return {}


def _storage(fake: RecordingBotoClient, timeout: float = 0.1) -> ObjectStorageClient:
    storage = ObjectStorageClient.__new__(ObjectStorageClient)
    storage.bucket = "documents"
    storage._client = fake
    storage._operation_timeout_seconds = timeout
    return storage


CHECKSUM = "230d8358dc8e8890b4c58deeb62912ee2f20357ae92a5cc861b98e68fe31acb5"
KEY = "tenants/t/kb/k/documents/d/v1/a.txt"


@pytest.mark.asyncio
async def test_put_bytes_if_absent_uses_conditional_write_and_verifies_readback() -> None:
    fake = RecordingBotoClient()
    storage = _storage(fake)

    stored = await storage.put_bytes_if_absent(
        key=KEY,
        content=b"body",
        content_type="text/plain",
        checksum_sha256=CHECKSUM,
    )

    assert fake.put_calls[0]["IfNoneMatch"] == "*"
    assert fake.put_calls[0]["Metadata"] == {OBJECT_CHECKSUM_METADATA_KEY: CHECKSUM}
    assert stored == StoredObject(content_length=4, etag="etag-1", checksum_sha256=CHECKSUM)


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [403, 500])
async def test_stat_object_returns_none_only_for_confirmed_404(status_code: int) -> None:
    fake = RecordingBotoClient()
    fake.head_error = _client_error(404)
    storage = _storage(fake)

    assert await storage.stat_object(key=KEY) is None

    fake.head_error = _client_error(status_code, "https://secret.example access denied")
    with pytest.raises(ObjectStorageError, match="Unable to read document object") as error:
        await storage.stat_object(key=KEY)
    assert "secret.example" not in str(error.value)
    assert "secret" not in str(error.value)


@pytest.mark.asyncio
async def test_stat_object_normalizes_metadata_and_etag() -> None:
    fake = RecordingBotoClient()
    fake.head_response = {
        "ContentLength": 7,
        "ETag": '  "quoted-etag"  ',
        "Metadata": {"KNOWLEDGEOS-SHA256": CHECKSUM, "X-Custom": "value"},
    }
    storage = _storage(fake)

    stored = await storage.stat_object(key=KEY)

    assert stored == StoredObject(content_length=7, etag="quoted-etag", checksum_sha256=CHECKSUM)


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [409, 412])
async def test_conditional_conflict_returns_exact_existing_object_after_head(
    status_code: int,
) -> None:
    fake = RecordingBotoClient()
    fake.put_error = _client_error(status_code, "https://secret.example denied with token")
    storage = _storage(fake)

    stored = await storage.put_bytes_if_absent(
        key=KEY,
        content=b"body",
        content_type="text/plain",
        checksum_sha256=CHECKSUM,
    )

    assert stored.content_length == 4
    assert len(fake.head_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("head_response", [None, {"ContentLength": 5, "Metadata": {}}])
async def test_conditional_conflict_without_exact_existing_object_is_safe_conflict(
    head_response: dict[str, object] | None,
) -> None:
    fake = RecordingBotoClient()
    fake.put_error = _client_error(412)
    if head_response is None:
        fake.head_error = _client_error(404)
    else:
        fake.head_response = head_response
    storage = _storage(fake)

    with pytest.raises(ObjectStorageConflictError) as error:
        await storage.put_bytes_if_absent(
            key=KEY,
            content=b"body",
            content_type="text/plain",
            checksum_sha256=CHECKSUM,
        )
    assert str(error.value) == "Document object already exists with different content"


@pytest.mark.asyncio
async def test_provider_errors_are_safe_and_do_not_expose_raw_error_text() -> None:
    fake = RecordingBotoClient()
    fake.put_error = _client_error(
        500,
        "https://secret.example/bucket?access_key=AKIA-secret response body",
    )
    storage = _storage(fake)

    with pytest.raises(ObjectStorageError, match="Unable to upload document object") as error:
        await storage.put_bytes_if_absent(
            key=KEY,
            content=b"body",
            content_type="text/plain",
            checksum_sha256=CHECKSUM,
        )
    assert "secret.example" not in str(error.value)
    assert "AKIA-secret" not in str(error.value)
    assert "response body" not in str(error.value)
    formatted_traceback = "".join(
        traceback.format_exception(type(error.value), error.value, error.value.__traceback__)
    )
    assert "secret.example" not in formatted_traceback
    assert "AKIA-secret" not in formatted_traceback
    assert "response body" not in formatted_traceback


@pytest.mark.asyncio
async def test_zero_byte_write_with_missing_content_length_is_not_verified() -> None:
    fake = RecordingBotoClient()
    fake.head_response = {"ETag": '"empty"', "Metadata": {"KnowledgeOS-SHA256": CHECKSUM}}
    storage = _storage(fake)

    with pytest.raises(ObjectStorageError, match="Unable to read document object"):
        await storage.put_bytes_if_absent(
            key=KEY,
            content=b"",
            content_type="text/plain",
            checksum_sha256=CHECKSUM,
        )


class BlockingPutClient(RecordingBotoClient):
    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()
        self.completed = threading.Event()

    def put_object(self, **kwargs: object) -> dict[str, object]:
        self.put_calls.append(kwargs)
        self.started.set()
        self.release.wait(timeout=2)
        self.completed.set()
        return {}


@pytest.mark.asyncio
async def test_put_timeout_is_safe_and_does_not_delete_ambiguous_object() -> None:
    fake = BlockingPutClient()
    storage = _storage(fake, timeout=0.01)
    task = asyncio.create_task(
        storage.put_bytes_if_absent(
            key=KEY,
            content=b"body",
            content_type="text/plain",
            checksum_sha256=CHECKSUM,
        )
    )
    await asyncio.to_thread(fake.started.wait, 1)

    with pytest.raises(ObjectStorageError, match="Unable to upload document object"):
        await task
    assert not hasattr(fake, "delete_calls")
    fake.release.set()
    await asyncio.to_thread(fake.completed.wait, 1)
    assert await storage.stat_object(key=KEY) == StoredObject(4, "etag-1", CHECKSUM)


@pytest.mark.asyncio
async def test_put_caller_cancellation_is_preserved_and_does_not_delete_ambiguous_object() -> None:
    fake = BlockingPutClient()
    storage = _storage(fake, timeout=1)
    task = asyncio.create_task(
        storage.put_bytes_if_absent(
            key=KEY,
            content=b"body",
            content_type="text/plain",
            checksum_sha256=CHECKSUM,
        )
    )
    await asyncio.to_thread(fake.started.wait, 1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    fake.release.set()
    await asyncio.to_thread(fake.completed.wait, 1)
    assert await storage.stat_object(key=KEY) == StoredObject(4, "etag-1", CHECKSUM)
