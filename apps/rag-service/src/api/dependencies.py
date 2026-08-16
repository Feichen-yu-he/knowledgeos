"""FastAPI dependency wiring kept separate from route behavior."""

from __future__ import annotations

from fastapi import Request

from retrieval.service import VectorRetrievalService


def get_retrieval_service(request: Request) -> VectorRetrievalService:
    return request.app.state.retrieval_service  # type: ignore[no-any-return]
