"""Composition root — all FastAPI Depends() bindings live here."""

import json
import logging
from functools import lru_cache
from typing import Annotated, Callable

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import TokenExpiredError, UnauthorizedError
from app.core.middleware.jwt_handler import require_role, get_user_id_from_bearer
from app.core.ratelimit import enforce_rate_limits, get_client_ip
from app.db.session import get_db

logger = logging.getLogger(__name__)

# Providers
from app.providers.classifiers.main_query_classifer_pipeline import (
    MainQueryClassifierPipeline,
)
from app.providers.embeddings.factory import make_embedder
from app.providers.email.factory import make_email_provider
from app.providers.external.dotnet_document_client import DotNetDocumentClient
from app.providers.speech.deepgram_provider import DeepgramSTTProvider
from app.providers.vectordb.factory import make_vectordb

# Repositories
from app.repository.memory import documents_store
from app.repository.sql.client_repo import ClientRepository
from app.repository.sql.email_repo import EmailRepository
from app.repository.sql.features_repo import FeaturesRepository
from app.repository.sql.chat_repo import ChatRepository
from app.repository.sql.user_repo import UserRepository

# Services
from app.services.routes.auth_service import AuthService
from app.services.routes.chat_service import ChatService
from app.services.routes.client_service import ClientService
from app.services.routes.document_service import DocumentService
from app.services.routes.email_service import EmailRecordService
from app.services.routes.features_service import FeaturesService
from app.services.routes.retrieval_service import RetrievalService
from app.services.routes.send_email_service import EmailService


# ============================================================
# DATABASE
# ============================================================

DbDep = Annotated[AsyncSession, Depends(get_db)]


# ============================================================
# AUTH SERVICE
# ============================================================

async def get_user_repository(session: DbDep) -> UserRepository:
    return UserRepository(session)


UserRepositoryDep = Annotated[UserRepository, Depends(get_user_repository)]


async def get_auth_service(users: UserRepositoryDep) -> AuthService:
    return AuthService(users)


AuthServiceDep = Annotated[
    AuthService,
    Depends(get_auth_service),
]


# ============================================================
# CLIENT
# ============================================================

async def get_client_repository(
    session: DbDep,
) -> ClientRepository:
    return ClientRepository(session)


ClientRepositoryDep = Annotated[
    ClientRepository,
    Depends(get_client_repository),
]


async def get_client_service(
    client_repo: ClientRepositoryDep,
) -> ClientService:
    return ClientService(client_repository=client_repo)


ClientServiceDep = Annotated[
    ClientService,
    Depends(get_client_service),
]


# ============================================================
# EMAIL RECORD
# ============================================================

async def get_email_repository(
    session: DbDep,
) -> EmailRepository:
    return EmailRepository(session)


EmailRepositoryDep = Annotated[
    EmailRepository,
    Depends(get_email_repository),
]


async def get_email_record_service(
    email_repo: EmailRepositoryDep,
) -> EmailRecordService:
    return EmailRecordService(email_repo=email_repo)


EmailRecordServiceDep = Annotated[
    EmailRecordService,
    Depends(get_email_record_service),
]


# ============================================================
# FEATURES
# ============================================================

async def get_feature_repository(
    session: DbDep,
) -> FeaturesRepository:
    return FeaturesRepository(session)


FeaturesRepositoryDep = Annotated[
    FeaturesRepository,
    Depends(get_feature_repository),
]


async def get_feature_service(
    feature_repo: FeaturesRepositoryDep,
) -> FeaturesService:
    return FeaturesService(feature_repo)


FeaturesServiceDep = Annotated[
    FeaturesService,
    Depends(get_feature_service),
]


# ============================================================
# CLASSIFIER
# ============================================================

async def get_classifier_pipeline(
    features_service: FeaturesServiceDep,
) -> MainQueryClassifierPipeline:
    return MainQueryClassifierPipeline(
        features_service=features_service,
    )


ClassifierPipelineDep = Annotated[
    MainQueryClassifierPipeline,
    Depends(get_classifier_pipeline),
]


# ============================================================
# CHAT
# ============================================================

async def get_chat_repository(
    session: DbDep,
) -> ChatRepository:
    return ChatRepository(session)


ChatRepositoryDep = Annotated[
    ChatRepository,
    Depends(get_chat_repository),
]

async def get_chat_service(
    chat_repo: ChatRepositoryDep,
    classifier_pipeline: ClassifierPipelineDep,
    email_repo: EmailRepositoryDep,
    client_repo: ClientRepositoryDep,
    features_service: FeaturesServiceDep, 
) -> ChatService:
    return ChatService(
        chat_repo=chat_repo,
        classifier_pipeline=classifier_pipeline,
        email_repo= email_repo,
        client_repo= client_repo,
        features_service=features_service, 
    )


ChatServiceDep = Annotated[
    ChatService,
    Depends(get_chat_service),
]


# ============================================================
# RETRIEVAL
# ============================================================

def get_retrieval_service() -> RetrievalService:
    return RetrievalService(
        embedder=make_embedder(),
        vectordb=make_vectordb(),
    )


# ============================================================
# DOTNET DOCUMENT CLIENT
# ============================================================

@lru_cache(maxsize=1)
def get_dotnet_client() -> DotNetDocumentClient:
    return DotNetDocumentClient()


# ============================================================
# DOCUMENT SERVICE
# ============================================================

def get_document_service() -> DocumentService:
    return DocumentService(
        documents=documents_store,
        retrieval=get_retrieval_service(),
        dotnet_client=get_dotnet_client(),
    )


DocumentServiceDep = Annotated[
    DocumentService,
    Depends(get_document_service),
]


# # ============================================================
# # EMAIL SERVICE
# # ============================================================

# async def get_email_repository(
#     session: DbDep,
# ) -> EmailRepository:
#     return EmailRepository(session)


# EmailRepositoryDep = Annotated[
#     EmailRepository,
#     Depends(get_email_repository),
# ]


# async def get_email_record_service(
#     email_repo: EmailRepositoryDep,
# ) -> EmailRecordService:
#     return EmailRecordService(email_repo=email_repo)


# EmailRecordServiceDep = Annotated[
#     EmailRecordService,
#     Depends(get_email_record_service),
# ]


# ============================================================
# EMAIL SENDING SERVICE
# ============================================================

def get_send_email_service() -> EmailService:
    return EmailService(
        provider=make_email_provider(),
    )


SendEmailServiceDep = Annotated[
    EmailService,
    Depends(get_send_email_service),
]


# ============================================================
# DEEPGRAM
# ============================================================

@lru_cache(maxsize=1)
def get_deepgram_provider() -> DeepgramSTTProvider:
    return DeepgramSTTProvider()


DeepgramProviderDep = Annotated[
    DeepgramSTTProvider,
    Depends(get_deepgram_provider),
]


# ============================================================
# PER-ENDPOINT RATE LIMITING
# ============================================================

async def _user_id_from_request_payload(request: Request) -> str | None:
    """The user id the frontend sent explicitly with the request — used only by
    the public endpoints that carry it (rule 4: /chat/messages, /speech/transcribe).
    Checks query param, then JSON body, then multipart/form field.

    Never raises: a resolution failure just degrades to token / IP-only limiting.
    """
    explicit = request.query_params.get("user_id")
    if explicit and explicit.strip():
        return explicit.strip()

    content_type = request.headers.get("content-type", "")
    try:
        if content_type.startswith("application/json"):
            raw = await request.body()          # cached by Starlette; endpoint re-reads fine
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("user_id") not in (None, ""):
                    return str(data["user_id"]).strip()
        elif content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
            form = await request.form()          # cached; endpoint re-reads fine
            value = form.get("user_id")
            if value not in (None, ""):
                return str(value).strip()
    except Exception:
        logger.debug("rate-limit: could not read user_id from request body", exc_info=True)

    return None


def rate_limit(rule_name: str, *, user_id_in_payload: bool = False) -> Callable:
    """FastAPI dependency enforcing the RATE_LIMITS[rule_name] budget for a
    route (falls back to RATE_LIMIT_DEFAULT). Limits per resolved user id AND
    per client IP independently; blocks with 429 when either is exceeded.

    user id resolution (rule 2 & 4):
      * user_id_in_payload=True  -> take it from the request (query/body/form),
        falling back to the access token. Use for the public endpoints that
        send a user id: "chat:message", "speech:transcribe".
      * user_id_in_payload=False -> take it from the access token only
        (authenticated routes); anonymous callers are limited by IP alone.

    Usage:
        @router.post("/messages",
                     dependencies=[Depends(rate_limit("chat:message", user_id_in_payload=True))])
        # or router-wide:
        APIRouter(prefix="/features", dependencies=[Depends(rate_limit("features"))])
    """
    async def _dependency(request: Request) -> None:
        rule = settings.RATE_LIMITS.get(rule_name, settings.RATE_LIMIT_DEFAULT)

        user_id: str | None = None
        if user_id_in_payload:
            user_id = await _user_id_from_request_payload(request)
            logger.debug("rate_limit from payload: user_id_in_payload=%s, resolved user_id=%s", user_id_in_payload, user_id)
        if not user_id:
            try:
                user_id = get_user_id_from_bearer(request)
            except (TokenExpiredError, UnauthorizedError):
                user_id = None
            except Exception as e:
                logger.debug("Failed to extract user_id from bearer in rate limiter: %s", e)
                user_id = None
            logger.debug("rate_limit from access token: user_id_in_payload=%s, resolved user_id=%s", user_id_in_payload, user_id)
        client_ip = get_client_ip(request)
        await enforce_rate_limits(
            rule_name=rule_name, rule=rule, user_id=user_id, client_ip=client_ip
        )

    return _dependency


# ============================================================
# JWT / ROLES
# ============================================================

AdminDep = Annotated[
    dict,
    Depends(require_role("admin")),
]

UserDep = Annotated[
    dict,
    Depends(require_role("user", "admin")),
]


# ============================================================
# PUBLIC EXPORTS
# ============================================================

__all__ = [
    # Database
    "get_db",
    "DbDep",

    # Auth
    "get_auth_service",
    "AuthServiceDep",

    # Client
    "get_client_repository",
    "ClientRepositoryDep",
    "get_client_service",
    "ClientServiceDep",

    # Email records
    "get_email_repository",
    "EmailRepositoryDep",
    "get_email_record_service",
    "EmailRecordServiceDep",

    # Features
    "get_feature_repository",
    "FeaturesRepositoryDep",
    "get_feature_service",
    "FeaturesServiceDep",

    # Classifier
    "get_classifier_pipeline",
    "ClassifierPipelineDep",

    # Chat
    "get_chat_service",
    "ChatServiceDep",

    # Documents
    "get_document_service",
    "DocumentServiceDep",
    "get_retrieval_service",
    "get_dotnet_client",

    # Email sending
    "get_send_email_service",
    "SendEmailServiceDep",

    # Speech
    "get_deepgram_provider",
    "DeepgramProviderDep",

    # Rate limiting
    "rate_limit",

    # Roles
    "AdminDep",
    "UserDep",
]
