"""FastAPI dependency wiring kept separate from route behavior."""

from __future__ import annotations

from fastapi import Request

from answering.service import AnswersService
from retrieval.service import VectorRetrievalService


def get_retrieval_service(request: Request) -> VectorRetrievalService:
    return request.app.state.retrieval_service  # type: ignore[no-any-return]


def get_answers_service(request: Request) -> AnswersService:
    return request.app.state.answers_service  # type: ignore[no-any-return]
