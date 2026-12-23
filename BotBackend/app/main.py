from app.core.logging_config import configure_logging
configure_logging()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.middleware.rate_limit_middleware import GlobalRateLimitMiddleware
from app.core.origin_validation import OriginHostMiddleware
from app.api.exception_handlers import register_exception_handlers
from app.api.v1 import auth, chat, documents, health, speech, email, features, user, client, nexus, admin_users, admin_env, admin_models, admin_mcp, admin_swarm, owner, contacts, devices, organizer, ambient, presence, claude_runs, google
from app.config import settings
from app.lifespan import lifespan



def create_app() -> FastAPI:
    app = FastAPI(title=settings.PROJECT_NAME, lifespan=lifespan)
    # Origin and Host validation middleware prevents DNS rebinding and cross-origin exploitation
    app.add_middleware(OriginHostMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(auth.router, prefix="/api/v1")
    app.include_router(chat.router, prefix="/api/v1")
    app.include_router(documents.router, prefix="/api/v1")
    app.include_router(speech.router, prefix="/api/v1")
    app.include_router(email.router, prefix="/api/v1")
    app.include_router(features.router, prefix="/api/v1")
    app.include_router(user.router, prefix="/api/v1")
    app.include_router(client.router, prefix="/api/v1")
    app.include_router(admin_users.router, prefix="/api/v1")
    app.include_router(admin_env.router, prefix="/api/v1")
    app.include_router(admin_models.router, prefix="/api/v1")
    app.include_router(admin_mcp.router, prefix="/api/v1")
    app.include_router(google.router, prefix="/api/v1")
    app.include_router(admin_swarm.router, prefix="/api/v1")
    app.include_router(owner.router, prefix="/api/v1")
    app.include_router(contacts.router, prefix="/api/v1")
    app.include_router(devices.router, prefix="/api/v1")
    from app.api.v1 import inbox
    app.include_router(inbox.router, prefix="/api/v1")
    app.include_router(organizer.router, prefix="/api/v1")
    from app.api.v1 import review  # the bell icon's list of things to review
    app.include_router(review.router, prefix="/api/v1")
    app.include_router(ambient.router, prefix="/api/v1")
    app.include_router(presence.router, prefix="/api/v1")
    app.include_router(claude_runs.router, prefix="/api/v1")
    app.include_router(nexus.router)
    return app


app = create_app()
