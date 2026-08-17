"""Versioned API router composition."""

from fastapi import APIRouter

from api.routes import admin, auth, conversations, documents, health, knowledge_bases, retrievals

api_router = APIRouter()
api_router.include_router(auth.router, tags=["auth"])
api_router.include_router(knowledge_bases.router, tags=["knowledge-bases"])
api_router.include_router(documents.knowledge_base_router, tags=["documents"])
api_router.include_router(documents.document_router, tags=["documents"])
api_router.include_router(retrievals.router, tags=["retrievals"])
api_router.include_router(conversations.conversations_router, tags=["conversations"])
api_router.include_router(conversations.messages_router, tags=["messages"])
api_router.include_router(admin.router, tags=["admin"])
api_router.include_router(health.router, tags=["system"])
