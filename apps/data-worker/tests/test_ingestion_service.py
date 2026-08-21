from dataclasses import dataclass
from uuid import uuid4

import pytest

from core.config import Settings
from core.errors import FinalizationError, ProcessingError
from indexing.qdrant_index import build_payload
from repositories.database import DocumentStatus, JobStatus, SourceType
from services.ingestion import IngestionService, ProcessingDisposition
from stream_queue.events import IngestionEvent


@dataclass
class Job:
    id: object
    document_id: object
    tenant_id: object
    job_type: str = "ingest"
    status: JobStatus = JobStatus.QUEUED
    retry_count: int = 0
    max_retries: int = 3


@dataclass
class Document:
    id: object
    tenant_id: object
    knowledge_base_id: object
    status: DocumentStatus = DocumentStatus.UPLOADED
    object_key: str = "object"
    mime_type: str = "text/plain"
    original_filename: str = "doc.txt"
    checksum: str = "a" * 64
    version: int = 1
    document_family_id: object = None
    security_level: int = 1
    source_type: SourceType = SourceType.UPLOAD


class RepositorySpy:
    def __init__(self, loaded: object) -> None:
        self.loaded = loaded
        self.claimed = 0
        self.succeeded = 0
        self.failed = 0
        self.delete_succeeded = 0
        self.delete_failed = 0
        self.claim_options: list[dict[str, object]] = []
        self.succeeded_chunks: list[object] = []
        self.superseded_document_ids: list[object] = []
        self.near_duplicates: list[object] = []
        self.succeed_kwargs: dict[str, object] = {}
        self.fail_kwargs: dict[str, object] = {}

    async def read_validated(self, **_: object) -> object:
        return self.loaded

    async def find_near_duplicates(self, **_: object) -> list[object]:
        return self.near_duplicates

    async def claim(self, _: object, **options: object) -> bool:
        self.claimed += 1
        self.claim_options.append(options)
        return True

    async def recover_stale_running(self, **_: object) -> object:
        from repositories.database import RunningRecoveryStatus

        return RunningRecoveryStatus.ACTIVE

    async def progress(self, *_: object) -> None:
        return None

    async def succeed(self, **kwargs: object) -> list[object]:
        self.succeeded += 1
        self.succeed_kwargs = dict(kwargs)
        self.succeeded_chunks = list(kwargs["chunks"])
        return self.superseded_document_ids

    async def fail(self, **kwargs: object) -> None:
        self.failed += 1
        self.fail_kwargs = dict(kwargs)

    async def succeed_delete(self, **_: object) -> None:
        self.delete_succeeded += 1

    async def fail_delete(self, **_: object) -> None:
        self.delete_failed += 1


class Storage:
    async def download(self, _: str) -> bytes:
        return b"usable text"


class Embedder:
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[0.0] * 1024 for _ in texts]


class Index:
    def __init__(self) -> None:
        self.replaced = 0
        self.deleted: list[list[object]] = []
        self.deleted_documents: list[dict[str, object]] = []

    async def replace_document(self, **_: object) -> list[object]:
        self.replaced += 1
        return []

    async def delete_point_ids(self, point_ids: list[object]) -> None:
        self.deleted.append(point_ids)

    async def delete_points_by_document(self, **kwargs: object) -> None:
        self.deleted_documents.append(kwargs)


class PayloadIndex(Index):
    def __init__(self) -> None:
        super().__init__()
        self.payload: dict[str, object] | None = None

    async def replace_document(self, **kwargs: object) -> list[object]:
        document = kwargs["document"]
        chunks = kwargs["chunks"]
        self.payload = build_payload(document=document, chunk=chunks[0])
        return await super().replace_document(**kwargs)


class FailingIndex(Index):
    async def replace_document(self, **_: object) -> list[object]:
        raise ProcessingError("indexing_failed", "Qdrant unavailable")


class FailingDeleteIndex(Index):
    async def delete_points_by_document(self, **_: object) -> None:
        raise ProcessingError("indexing_failed", "Qdrant unavailable")


class FailingRepository(RepositorySpy):
    async def succeed(self, **_: object) -> None:
        raise RuntimeError("database commit failed")


class FailingDeleteRepository(RepositorySpy):
    async def succeed_delete(self, **_: object) -> None:
        raise RuntimeError("database commit failed")


def event(
    job_id: object,
    tenant_id: object,
    document_id: object,
    job_type: str = "ingest",
    security_level: int | None = None,
) -> IngestionEvent:
    from datetime import UTC, datetime

    return IngestionEvent(
        job_id,
        tenant_id,
        document_id,
        job_type,
        datetime.now(UTC),
        "trace",
        security_level,
    )


@pytest.mark.asyncio
async def test_mismatched_document_or_job_type_never_claims() -> None:
    tenant_id, job_id = uuid4(), uuid4()
    job = Job(job_id, uuid4(), tenant_id)
    repository = RepositorySpy((job, Document(job.document_id, tenant_id, uuid4())))
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    await service.process(event(job_id, tenant_id, uuid4()))
    assert repository.claimed == repository.succeeded == repository.failed == 0


@pytest.mark.asyncio
async def test_active_running_job_remains_pending() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (
            Job(job_id, document_id, tenant_id, status=JobStatus.RUNNING),
            Document(document_id, tenant_id, uuid4()),
        )
    )
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    assert (
        await service.process(event(job_id, tenant_id, document_id))
        == ProcessingDisposition.PENDING
    )
    assert repository.claimed == 0


@pytest.mark.asyncio
async def test_terminal_job_is_safe_ack_noop() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (
            Job(job_id, document_id, tenant_id, status=JobStatus.SUCCEEDED),
            Document(document_id, tenant_id, uuid4()),
        )
    )
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    assert await service.process(event(job_id, tenant_id, document_id)) == ProcessingDisposition.ACK
    assert repository.claimed == 0


@pytest.mark.asyncio
async def test_ready_document_old_event_never_claims() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    job = Job(job_id, document_id, tenant_id)
    repository = RepositorySpy(
        (job, Document(document_id, tenant_id, uuid4(), status=DocumentStatus.READY))
    )
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    await service.process(event(job_id, tenant_id, document_id))
    assert repository.claimed == 0


@pytest.mark.asyncio
async def test_success_path_claims_and_persists_once() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    job = Job(job_id, document_id, tenant_id)
    repository = RepositorySpy((job, Document(document_id, tenant_id, uuid4())))
    index = Index()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )
    await service.process(event(job_id, tenant_id, document_id))
    assert repository.claimed == repository.succeeded == 1
    assert repository.failed == 0
    assert index.replaced == 1
    assert all(chunk.id is not None for chunk in repository.succeeded_chunks)


@pytest.mark.asyncio
async def test_replacement_success_cleans_up_only_the_superseded_document_vectors() -> None:
    tenant_id, job_id, document_id, superseded_document_id = uuid4(), uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (Job(job_id, document_id, tenant_id), Document(document_id, tenant_id, uuid4()))
    )
    repository.superseded_document_ids = [superseded_document_id]
    index = Index()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )

    assert await service.process(event(job_id, tenant_id, document_id)) == ProcessingDisposition.ACK
    assert index.deleted_documents == [
        {"document_id": superseded_document_id, "tenant_id": tenant_id}
    ]


@pytest.mark.asyncio
async def test_deleted_document_delete_job_removes_tenant_scoped_points_and_succeeds() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    job = Job(job_id, document_id, tenant_id, job_type="delete")
    document = Document(document_id, tenant_id, uuid4(), status=DocumentStatus.DELETED)
    repository = RepositorySpy((job, document))
    index = Index()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )
    assert (
        await service.process(event(job_id, tenant_id, document_id, job_type="delete"))
        == ProcessingDisposition.ACK
    )
    assert repository.claimed == repository.delete_succeeded == 1
    assert repository.failed == repository.delete_failed == repository.succeeded == 0
    assert repository.claim_options == [{"preserve_document_status": True}]
    assert index.deleted_documents == [{"document_id": document_id, "tenant_id": tenant_id}]
    assert document.status == DocumentStatus.DELETED


@pytest.mark.asyncio
async def test_delete_qdrant_failure_is_durably_failed_without_restoring_document() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    document = Document(document_id, tenant_id, uuid4(), status=DocumentStatus.DELETED)
    repository = RepositorySpy((Job(job_id, document_id, tenant_id, job_type="delete"), document))
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=FailingDeleteIndex(),
        settings=Settings(),
    )
    assert (
        await service.process(event(job_id, tenant_id, document_id, job_type="delete"))
        == ProcessingDisposition.ACK
    )
    assert repository.delete_failed == 1
    assert repository.delete_succeeded == repository.succeeded == repository.failed == 0
    assert document.status == DocumentStatus.DELETED


@pytest.mark.asyncio
async def test_duplicate_terminal_delete_event_is_safe_ack_noop() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (
            Job(job_id, document_id, tenant_id, job_type="delete", status=JobStatus.SUCCEEDED),
            Document(document_id, tenant_id, uuid4(), status=DocumentStatus.DELETED),
        )
    )
    index = Index()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )
    assert (
        await service.process(event(job_id, tenant_id, document_id, job_type="delete"))
        == ProcessingDisposition.ACK
    )
    assert repository.claimed == repository.delete_succeeded == repository.delete_failed == 0
    assert index.deleted_documents == []


@pytest.mark.asyncio
async def test_non_delete_event_for_deleted_document_remains_safe_ack_noop() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (
            Job(job_id, document_id, tenant_id),
            Document(document_id, tenant_id, uuid4(), status=DocumentStatus.DELETED),
        )
    )
    index = Index()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )
    assert await service.process(event(job_id, tenant_id, document_id)) == ProcessingDisposition.ACK
    assert repository.claimed == 0
    assert index.replaced == 0


@pytest.mark.asyncio
async def test_delete_finalization_failure_preserves_pending_delivery() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = FailingDeleteRepository(
        (
            Job(job_id, document_id, tenant_id, job_type="delete"),
            Document(document_id, tenant_id, uuid4(), status=DocumentStatus.DELETED),
        )
    )
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    with pytest.raises(FinalizationError):
        await service.process(event(job_id, tenant_id, document_id, job_type="delete"))
    assert repository.delete_succeeded == repository.delete_failed == 0


@pytest.mark.asyncio
async def test_qdrant_failure_is_durably_marked_failed() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (Job(job_id, document_id, tenant_id), Document(document_id, tenant_id, uuid4()))
    )
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=FailingIndex(),
        settings=Settings(),
    )
    await service.process(event(job_id, tenant_id, document_id))
    assert repository.failed == 1 and repository.succeeded == 0


@pytest.mark.asyncio
async def test_postgres_finalization_failure_compensates_and_reraises() -> None:
    from core.errors import FinalizationError

    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = FailingRepository(
        (Job(job_id, document_id, tenant_id), Document(document_id, tenant_id, uuid4()))
    )
    index = Index()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )
    with pytest.raises(FinalizationError):
        await service.process(event(job_id, tenant_id, document_id))
    assert len(index.deleted) == 1


@pytest.mark.asyncio
async def test_duplicate_document_is_marked_failed() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (Job(job_id, document_id, tenant_id), Document(document_id, tenant_id, uuid4()))
    )
    repository.near_duplicates = [uuid4()]
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    assert await service.process(event(job_id, tenant_id, document_id)) == ProcessingDisposition.ACK
    assert repository.failed == 1
    assert repository.succeeded == 0
    assert repository.fail_kwargs["code"] == "duplicate_document"


@pytest.mark.asyncio
async def test_success_path_persists_quality_and_fingerprint() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    repository = RepositorySpy(
        (Job(job_id, document_id, tenant_id), Document(document_id, tenant_id, uuid4()))
    )
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    await service.process(event(job_id, tenant_id, document_id))
    assert repository.succeed_kwargs["fingerprint"] is not None
    assert isinstance(repository.succeed_kwargs["quality_score"], float)
    assert repository.succeed_kwargs["security_level"] == 1


@pytest.mark.asyncio
async def test_v1_event_without_security_level_persists_document_security_level() -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    document = Document(document_id, tenant_id, uuid4(), security_level=2)
    repository = RepositorySpy((Job(job_id, document_id, tenant_id), document))
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=Index(),
        settings=Settings(),
    )
    await service.process(event(job_id, tenant_id, document_id))
    assert repository.succeed_kwargs["security_level"] == 2


@pytest.mark.asyncio
async def test_v2_security_mismatch_warns_and_uses_document_value_for_db_and_qdrant(
    caplog: pytest.LogCaptureFixture,
) -> None:
    tenant_id, job_id, document_id = uuid4(), uuid4(), uuid4()
    document = Document(document_id, tenant_id, uuid4(), security_level=2)
    repository = RepositorySpy((Job(job_id, document_id, tenant_id), document))
    index = PayloadIndex()
    service = IngestionService(
        repository=repository,
        storage=Storage(),
        embedder=Embedder(),
        index=index,
        settings=Settings(),
    )

    with caplog.at_level("WARNING"):
        disposition = await service.process(event(job_id, tenant_id, document_id, security_level=3))

    assert disposition == ProcessingDisposition.ACK
    assert repository.claimed == repository.succeeded == 1
    assert repository.succeed_kwargs["security_level"] == 2
    assert index.payload is not None and index.payload["security_level"] == 2
    assert "ingestion_event_security_level_mismatch" in caplog.text
