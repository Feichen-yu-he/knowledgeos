"""Tenant-scoped knowledge-base and member management HTTP API."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.dependencies.auth import require_active_user
from api.schemas.knowledge_base import (
    AddKnowledgeBaseMemberRequest,
    CreateKnowledgeBaseRequest,
    KnowledgeBaseListResponse,
    KnowledgeBaseMemberListResponse,
    KnowledgeBaseMemberResponse,
    KnowledgeBaseResponse,
)
from modules.identity.auth_service import CurrentUser
from modules.knowledge_base.service import (
    KnowledgeBaseConflictError,
    KnowledgeBaseDeleteConflictError,
    KnowledgeBaseForbiddenError,
    KnowledgeBaseNotFoundError,
    add_knowledge_base_member,
    create_knowledge_base,
    delete_knowledge_base,
    list_knowledge_base_members,
    list_knowledge_bases,
)
from repositories.session import get_db_session

router = APIRouter(prefix="/knowledge-bases")


@router.get("", response_model=KnowledgeBaseListResponse)
async def get_knowledge_bases(
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeBaseListResponse:
    return KnowledgeBaseListResponse(
        items=await list_knowledge_bases(session, current_user=current_user)
    )


@router.post("", response_model=KnowledgeBaseResponse, status_code=status.HTTP_201_CREATED)
async def post_knowledge_base(
    payload: CreateKnowledgeBaseRequest,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeBaseResponse:
    try:
        return await create_knowledge_base(
            session,
            current_user=current_user,
            name=payload.name,
            description=payload.description,
        )
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except KnowledgeBaseConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Knowledge-base name already exists",
        ) from None
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from None


@router.get("/{knowledge_base_id}/members", response_model=KnowledgeBaseMemberListResponse)
async def get_knowledge_base_members(
    knowledge_base_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeBaseMemberListResponse:
    try:
        return KnowledgeBaseMemberListResponse(
            items=await list_knowledge_base_members(
                session,
                current_user=current_user,
                knowledge_base_id=knowledge_base_id,
            )
        )
    except KnowledgeBaseNotFoundError:
        raise _knowledge_base_not_found() from None


@router.post(
    "/{knowledge_base_id}/members",
    response_model=KnowledgeBaseMemberResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_knowledge_base_member(
    knowledge_base_id: UUID,
    payload: AddKnowledgeBaseMemberRequest,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> KnowledgeBaseMemberResponse:
    try:
        return await add_knowledge_base_member(
            session,
            current_user=current_user,
            knowledge_base_id=knowledge_base_id,
            user_id=payload.user_id,
            member_role=payload.member_role,
        )
    except KnowledgeBaseNotFoundError:
        raise _knowledge_base_not_found() from None
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except KnowledgeBaseConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Knowledge-base member already exists",
        ) from None


@router.delete("/{knowledge_base_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_knowledge_base_route(
    knowledge_base_id: UUID,
    current_user: Annotated[CurrentUser, Depends(require_active_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    try:
        await delete_knowledge_base(
            session,
            current_user=current_user,
            knowledge_base_id=knowledge_base_id,
        )
    except KnowledgeBaseNotFoundError:
        raise _knowledge_base_not_found() from None
    except KnowledgeBaseForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role"
        ) from None
    except KnowledgeBaseDeleteConflictError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _knowledge_base_not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Knowledge base not found")
