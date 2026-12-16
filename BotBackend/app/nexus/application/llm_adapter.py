from __future__ import annotations

import inspect
import logging
from typing import Any

from app.services.pipeline.query_preprocessing_service import QueryLLMService

logger = logging.getLogger(__name__)


class NexusLLMAdapter:
    """
    Adapter between NEXUS and the application's existing
    LLM abstraction and Vision Grounding reasoning services.
    """

    def __init__(
        self,
        provider: Any,
        query_llm: QueryLLMService | None = None,
    ) -> None:

        self.provider = provider
        self.query_llm = query_llm or QueryLLMService()

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> str:

        try:
            chat_kwargs: dict[str, Any] = {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": 1024,
            }
            try:
                sig = inspect.signature(self.provider.chat)
                if "pipeline" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    chat_kwargs["pipeline"] = "planner"
            except (TypeError, ValueError):
                pass
            response = await self.provider.chat(**chat_kwargs)
        except Exception:
            logger.exception("NEXUS LLM provider failed")
            raise

        text = response if isinstance(response, str) else getattr(response, "text", None)
        if not isinstance(text, str):
            logger.error("NEXUS LLM provider returned an invalid response")
            raise RuntimeError("Unable to extract text from LLM response")
        return text

    async def analyze_screen(
        self,
        image_base64: str,
        user_goal: str,
        current_subgoal: str | None = None,
        action_history: list[dict[str, Any]] | None = None,
        screen_width: int = 1920,
        screen_height: int = 1080,
        ui_elements_text: str | None = None,
        foreground_window: str | None = None,
    ) -> dict[str, Any]:
        """Grounding reasoner for closed-loop screen navigation."""
        return await self.query_llm.analyze_screen_for_next_action(
            image_base64=image_base64,
            user_goal=user_goal,
            current_subgoal=current_subgoal,
            action_history=action_history,
            screen_width=screen_width,
            screen_height=screen_height,
            ui_elements_text=ui_elements_text,
            foreground_window=foreground_window,
        )
