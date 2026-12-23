from __future__ import annotations

import json
from typing import Awaitable, Callable

from app.prompts.nexus_control import (
    NEXUS_CONTROL_SYSTEM_PROMPT,
)

from app.nexus.domain.actions import NexusAction
from app.utils.llm_output import extract_json_object

from .registry import NexusCommandRegistry


LLMGenerateFunction = Callable[
    [str, str],
    Awaitable[str],
]


class NexusPlannerError(ValueError):
    pass


class NexusPlanner:

    def __init__(
        self,
        llm_generate: LLMGenerateFunction,
        registry: NexusCommandRegistry,
        fallback_generate: LLMGenerateFunction | None = None,
    ) -> None:

        self.llm_generate = llm_generate
        self.registry = registry
        self.fallback_generate = fallback_generate

    @staticmethod
    async def _default_groq_fallback(system_prompt: str, user_prompt: str) -> str:
        """Default fallback to Groq provider when Ollama plan produces an unknown action."""
        from app.providers.llm.factory import LLMFactory
        groq = LLMFactory.getLLMProviderName("groq")
        resp = await groq.chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=1024,
        )
        return resp if isinstance(resp, str) else getattr(resp, "text", str(resp))

    async def plan(
        self,
        user_query: str,
    ) -> NexusAction | None:

        if not user_query or not user_query.strip():
            raise NexusPlannerError(
                "User query cannot be empty"
            )

        system_prompt = (
            self._build_system_prompt()
        )

        raw_response = await self.llm_generate(
            system_prompt,
            user_query,
        )

        try:
            data = self._parse_json(raw_response)
        except NexusPlannerError:
            # One malformed reply should not fail the whole task: ask once more.
            raw_response = await self.llm_generate(
                system_prompt,
                f"{user_query}\n\nNote: Reply with the JSON object only. No explanation, no reasoning.",
            )
            data = self._parse_json(raw_response)

        action_name = data.get(
            "action"
        )
        execution_mode = str(data.get("execution_mode") or "cli").lower()
        gui_goal = data.get("gui_goal")

        if action_name is None:
            if execution_mode in {"gui_loop", "hybrid"} and gui_goal:
                action_name = "system.screenshot"
            else:
                return None

        # Validate that the planned action exists in the supported action catalog
        if not self.registry.exists(action_name):
            # 1. Retry once with "choose only from: <list>"
            valid_actions = [a["action"] for a in self.registry.all() if "action" in a]
            valid_list_str = ", ".join(valid_actions)
            retry_instruction = f"The action '{action_name}' is not recognized. You must choose only from: {valid_list_str}. Return valid JSON."

            retry_success = False
            try:
                retry_response = await self.llm_generate(
                    system_prompt,
                    f"{user_query}\n\nNote: {retry_instruction}",
                )
                retry_data = self._parse_json(retry_response)
                retry_action = retry_data.get("action")
                if retry_action and self.registry.exists(retry_action):
                    data = retry_data
                    action_name = retry_action
                    execution_mode = str(data.get("execution_mode") or "cli").lower()
                    gui_goal = data.get("gui_goal")
                    retry_success = True
            except Exception:
                retry_success = False

            # 2. If retry also yields an unknown action, fall back to Groq
            if not retry_success:
                fallback_fn = self.fallback_generate or self._default_groq_fallback
                fallback_response = await fallback_fn(
                    system_prompt,
                    user_query,
                )
                fallback_data = self._parse_json(fallback_response)
                fallback_action = fallback_data.get("action")
                if not fallback_action or not self.registry.exists(fallback_action):
                    raise NexusPlannerError(
                        f"Unknown action '{fallback_action or action_name}' rejected after retry and Groq fallback."
                    )
                data = fallback_data
                action_name = fallback_action
                execution_mode = str(data.get("execution_mode") or "cli").lower()
                gui_goal = data.get("gui_goal")

        try:
            return NexusAction(
                action=action_name,
                parameters=data.get(
                    "parameters",
                    {},
                ),
                execution_mode=execution_mode,
                gui_goal=gui_goal,
            )

        except Exception as exc:
            raise NexusPlannerError(
                f"Invalid planner action: {exc}"
            ) from exc

    def _build_system_prompt(
        self,
    ) -> str:
        actions = self.registry.all()
        compact_lines: list[str] = []
        for meta in actions:
            name = str(meta.get("action") or meta.get("name") or "").strip()
            if not name:
                continue
            schema = meta.get("parameters_schema") or {}
            props = list((schema.get("properties") or {}).keys())
            args_sig = ", ".join(props[:5])
            desc = " ".join(str(meta.get("description") or "").split())[:75]
            compact_lines.append(f"- {name}({args_sig}): {desc}")

        action_catalog = "\n".join(compact_lines)

        from app.services.operator_rules_service import get_operator_rules_service

        learned_rules = get_operator_rules_service().format_rules_for_prompt()
        rules_block = f"\n\n{learned_rules}" if learned_rules else ""

        from app.nexus.application.prompt_budget import date_and_home_line

        return (
            NEXUS_CONTROL_SYSTEM_PROMPT
            + "\n\nTHIS PC:\n"
            + date_and_home_line()
            + rules_block
            + "\n\n"
            + "Available actions:\n"
            + action_catalog
        )

    @staticmethod
    def _parse_json(
        raw_response: str,
    ) -> dict:

        if not isinstance(
            raw_response,
            str,
        ):
            raise NexusPlannerError(
                "LLM response must be a string"
            )

        text = raw_response.strip()

        # Remove ```json ... ``` if provider returns markdown.
        if text.startswith("```"):
            lines = text.splitlines()

            if lines:
                lines = lines[1:]

            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]

            text = "\n".join(lines).strip()

        # Try direct JSON first.
        try:
            result = json.loads(text)

            if not isinstance(result, dict):
                raise NexusPlannerError(
                    "Planner output must be a JSON object"
                )

            return result

        except json.JSONDecodeError:
            pass

        # Otherwise find the plan object inside any surrounding prose.
        result = extract_json_object(text, required_key="action")
        if result is None:
            raise NexusPlannerError(
                "LLM did not return valid JSON"
            )

        return result
