"""KnowledgeOS API bounded contexts and the persistent models they expose."""

from modules.conversation.models import (
    Conversation,
    Message,
    MessageCitation,
    MessageFeedback,
    RagRun,
)
from modules.document.chunk_models import DocumentChunk
from modules.document.models import Document
from modules.document.object_write import DocumentObjectWriteIntent
from modules.identity.models import Department, Role, User, UserRole
from modules.ingestion.models import IngestionJob
from modules.ingestion.outbox import IngestionJobOutbox
from modules.knowledge_base.models import KnowledgeBase, KnowledgeBaseMember
from modules.tenant.models import Tenant

ALL_MODELS = (
    Tenant,
    User,
    Department,
    Role,
    UserRole,
    KnowledgeBase,
    KnowledgeBaseMember,
    Document,
    DocumentChunk,
    DocumentObjectWriteIntent,
    IngestionJob,
    IngestionJobOutbox,
    Conversation,
    Message,
    RagRun,
    MessageCitation,
    MessageFeedback,
)
