"""Document upload, listing, and persistent ingestion-task HTTP API."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import AUTHENTICATION_ERROR_DETAIL, require_active_user
from api.schemas.document import (
    DeletedDocumentResponse,
    DocumentListResponse,
    IngestionJobResponse,
    UploadedDocumentResponse,
)
from clients.object_storage import (
    ObjectStorageClient,
    ObjectStorageConfigurationError,
    ObjectStorageError,
    get_object_storage_client,
)
from core.config import get_settings
from modules.document.object_write_service import (
    ObjectWriteAuthenticationError,
    ObjectWriteConflictError,
    ObjectWriteUnavailableError,
)
from modules.document.service import (
    DocumentDeleteConflictError,
    DocumentNotFoundError,
    DocumentRetryConflictError,
    DocumentValidationError,
    DocumentVersionConflictError,
    create_document_version,
    delete_document,
    list_documents,
    retry_document_ingestion,
    upload_document,
    validate_upload,
)
from modules.identity.auth_service import CurrentUser
from modules.knowledge_base.service import KnowledgeBaseForbiddenError, KnowledgeBaseNotFoundError
from repositories.session import get_db_session

knowledge_base_router = APIRouter(prefix="/knowledge-bases")
document_router = APIRouter(prefix="/documents")


@knowledge_base_router.post(
    "/{knowledge_base_id}/documents",
    response_model=UploadedDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_knowledge_base_document(
    knowledge_base_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    object_storage: Annotated[ObjectStorageClient, Depends(get_object_storage_client)],
    file: Annotated[UploadFile, File(...)],
    security_level: Annotated[int, Form(ge=0, le=3)] = 1,
    owner: Annotated[str | None, Form()] = None,
    effective_date: Annotated[date | None, Form()] = None,
    expiry_date: Annotated[date | None, Form()] = None,
) -> UploadedDocumentResponse:
    try:
        upload = await validate_upload(
            filename=file.filename,
            content_type=file.content_type,
            content=await file.read(get_settings().document_upload_max_bytes + 1),
            settings=get_settings(),
        )
        return await upload_document(
            session,
            current_user=current_user,
            knowledge_base_id=knowledge_base_id,
            upload=upload,
            object_storage=object_storage,
            security_level=security_level,
            owner=owner,
            effective_date=effective_date,
            expiry_date=expiry_date,
        )
    except KnowledgeBaseNotFoundError:
        raise _knowledge_base_not_found() from None
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except ObjectWriteAuthenticationError:
        raise _authentication_error() from None
    except DocumentValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from None
    except ObjectWriteConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except ObjectStorageConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Object storage is unavailable"
        ) from None
    except (ObjectStorageError, ObjectWriteUnavailableError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Object storage is unavailable"
        ) from None
    finally:
        await file.close()


@knowledge_base_router.get("/{knowledge_base_id}/documents", response_model=DocumentListResponse)
async def get_knowledge_base_documents(
    knowledge_base_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DocumentListResponse:
    try:
        return DocumentListResponse(
            items=await list_documents(
                session, current_user=current_user, knowledge_base_id=knowledge_base_id
            )
        )
    except KnowledgeBaseNotFoundError:
        raise _knowledge_base_not_found() from None


@document_router.post(
    "/{document_id}/ingestion-jobs/retry",
    response_model=IngestionJobResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_document_ingestion_job_retry(
    document_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> IngestionJobResponse:
    try:
        return await retry_document_ingestion(
            session,
            current_user=current_user,
            document_id=document_id,
        )
    except (DocumentNotFoundError, KnowledgeBaseNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        ) from None
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except DocumentRetryConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None


@document_router.post(
    "/{document_id}/versions",
    response_model=UploadedDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_document_version(
    document_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    object_storage: Annotated[ObjectStorageClient, Depends(get_object_storage_client)],
    file: Annotated[UploadFile, File(...)],
    security_level: Annotated[int, Form(ge=0, le=3)] = 1,
    owner: Annotated[str | None, Form()] = None,
    effective_date: Annotated[date | None, Form()] = None,
    expiry_date: Annotated[date | None, Form()] = None,
) -> UploadedDocumentResponse:
    try:
        upload = await validate_upload(
            filename=file.filename,
            content_type=file.content_type,
            content=await file.read(get_settings().document_upload_max_bytes + 1),
            settings=get_settings(),
        )
        return await create_document_version(
            session,
            current_user=current_user,
            document_id=document_id,
            upload=upload,
            object_storage=object_storage,
            security_level=security_level,
            owner=owner,
            effective_date=effective_date,
            expiry_date=expiry_date,
        )
    except (DocumentNotFoundError, KnowledgeBaseNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        ) from None
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except ObjectWriteAuthenticationError:
        raise _authentication_error() from None
    except DocumentVersionConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    except DocumentValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from None
    except ObjectStorageConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Object storage is unavailable"
        ) from None
    except (ObjectStorageError, ObjectWriteUnavailableError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Object storage is unavailable"
        ) from None
    finally:
        await file.close()


@document_router.delete(
    "/{document_id}",
    response_model=DeletedDocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_document_route(
    document_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DeletedDocumentResponse:
    try:
        return await delete_document(
            session,
            current_user=current_user,
            document_id=document_id,
        )
    except (DocumentNotFoundError, KnowledgeBaseNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        ) from None
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except DocumentDeleteConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None


def _knowledge_base_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")


def _authentication_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=AUTHENTICATION_ERROR_DETAIL,
        headers={"WWW-Authenticate": "Bearer"},
    )
