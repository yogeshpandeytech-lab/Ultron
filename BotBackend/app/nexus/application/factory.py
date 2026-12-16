from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app.nexus.infrastructure.redis_repository import (
    NexusRedisRepository,
)
from app.nexus.infrastructure.transport import (
    NexusTransport,
)

from .orchestrator import NexusOrchestrator
from .planner import NexusPlanner
from .policy import NexusPolicyService
from .registry import build_default_registry


LLMGenerateFunction = Callable[
    [str, str],
    Awaitable[str],
]


def build_nexus_orchestrator(
    *,
    llm_generate: LLMGenerateFunction,
    transport: NexusTransport,
    vision_analyze: Any | None = None,
    fallback_generate: LLMGenerateFunction | None = None,
) -> NexusOrchestrator:

    registry = build_default_registry()

    planner = NexusPlanner(
        llm_generate=llm_generate,
        registry=registry,
        fallback_generate=fallback_generate,
    )

    policy = NexusPolicyService(
        registry=registry,
    )

    repository = NexusRedisRepository()

    return NexusOrchestrator(
        planner=planner,
        policy=policy,
        repository=repository,
        transport=transport,
        vision_analyze=vision_analyze,
    )
