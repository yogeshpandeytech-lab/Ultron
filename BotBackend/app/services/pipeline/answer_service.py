# app/services/pipeline/answer_service.py

import json
import logging
import re

from app.config import settings
from app.core.exceptions import LLMGenerationError, ProviderError
from app.persona.models import PersonaSettings
from app.persona.prompt import build_persona_prompt
from app.persona.validator import validate_persona_output
from app.prompts.user_query_res_prompt import USER_QUERY_SYSTEM_PROMPT
from app.providers.llm.orchestrator import LLMOrchestrator
from app.utils.llm_output import extract_json_object

logger = logging.getLogger(__name__)

NEUTRAL_VALIDATOR_FALLBACKS: dict[str, str] = {
    "hinglish": "Main hamari baat-cheet ko poori tarah respectful aur helpful rakhna chahta hoon.",
    "english": "I must keep our conversation respectful and helpful.",
    "hindi": "मैं हमारी बातचीत को पूरी तरह से सम्मानजनक और सहायक रखना चाहता हूँ।",
}



NO_ANSWER_TEXT = "I could not find an answer to that in my documents. Try asking it as a task, or rephrase it."

# This path only answers from documents; it never runs anything. Seeing approval cards in the chat history, the model
# sometimes copied one ("Action 'app.launch' requires operator confirmation") although no step existed.
_FAKE_APPROVAL_RE = re.compile(r"requires operator confirmation|confirm karne par hi chalega|Aage badhne ki permission", re.I)
NOT_RUN_TEXT = (
    "Yeh kaam shuru nahi hua: maine ise sawaal samjha, kaam nahi. Ise seedha kaam ki tarah boliye, "
    "jaise \"Claude app kholo aur ...\"."
)

class AnswerService:
    """Owns final answer generation: builds the prompt, calls the orchestrator,
    and parses the structured JSON response (query answer + optional lead data)."""

    def __init__(self):
        self.orchestrator = LLMOrchestrator()

    async def generate_answer(
        self,
        query: str,
        context_chunks: list,
        history: list[dict],
        summary: str | None,
        persona_prompt: str | None = None,
        persona_settings: PersonaSettings | None = None,
        session_language: str = "hinglish",
    ) -> dict:
        context_text = "\n\n".join(c.text for c in context_chunks)
        summary_text = f"\n\nEarlier conversation summary: {summary}" if summary else ""
        assistant_name = settings.ASSISTANT_NAME
        system_prompt = USER_QUERY_SYSTEM_PROMPT.format(
            assistant_name=assistant_name,
            context=context_text,
            summary=summary_text,
        )

        if persona_prompt:
            system_prompt = f"{system_prompt}\n\n# PERSONALITY & TONE DIRECTIVE\n{persona_prompt}"

        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(history)
        messages.append({"role": "user", "content": query})

        try:
            response = await self.orchestrator.chat(messages=messages)
        except ProviderError as e:
            logger.error(f"All providers failed for answer generation: {e}")
            raise LLMGenerationError() from e

        parsed = self._parse_response(response.text)
        answer = parsed.get("query_response") if parsed else response.text
        if not str(answer or "").strip():
            # The model returned JSON with an empty reply. Say so plainly, so the chat turn can still be saved
            # (the database needs a message) and the owner sees an honest answer, not a blank one.
            logger.warning("Answer model returned an empty reply")
            answer = NO_ANSWER_TEXT
        elif _FAKE_APPROVAL_RE.search(str(answer)):
            logger.warning("Answer model invented an approval request; replaced with an honest reply")
            answer = NOT_RUN_TEXT

        if answer not in (NO_ANSWER_TEXT, NOT_RUN_TEXT):
            valid, reason, _ = validate_persona_output(answer)
            if not valid:
                logger.warning("Persona output validation failed (%s); regenerating once at roast 0", reason)
                answer = await self._regenerate_at_roast_0(
                    query=query,
                    context_text=context_text,
                    summary_text=summary_text,
                    history=history,
                    persona_settings=persona_settings,
                    session_language=session_language,
                )

        lead = None
        if parsed and parsed.get("is_client") is True:
            lead = {
                "name": parsed.get("name"),
                "contact": parsed.get("contact"),
                "requirement": parsed.get("requirement"),
                "email_body": parsed.get("email_body"),
            }
        return {"answer": answer, "lead": lead, "error": None}

    async def _regenerate_at_roast_0(
        self,
        query: str,
        context_text: str,
        summary_text: str,
        history: list[dict],
        persona_settings: PersonaSettings | None,
        session_language: str,
    ) -> str:
        """Regenerates answer once at roast level 0. If still rejected, falls back to neutral line in session language."""
        if persona_settings:
            roast_0_directive = build_persona_prompt(settings=persona_settings, session_roast_override=0)
        else:
            roast_0_directive = (
                "TONE: SERIOUS (Roast Level 0 - Serious).\n"
                "Be completely serious, polite, clear, and direct. Do NOT make jokes, sarcasm, or teasing."
            )

        system_prompt = USER_QUERY_SYSTEM_PROMPT.format(
            assistant_name=settings.ASSISTANT_NAME,
            context=context_text,
            summary=summary_text,
        ) + f"\n\n# PERSONALITY & TONE DIRECTIVE\n{roast_0_directive}"

        regen_messages = [{"role": "system", "content": system_prompt}]
        regen_messages.extend(history)
        regen_messages.append({"role": "user", "content": query})

        try:
            regen_resp = await self.orchestrator.chat(messages=regen_messages)
            regen_parsed = self._parse_response(regen_resp.text)
            candidate = regen_parsed.get("query_response") if regen_parsed else regen_resp.text
            if candidate:
                valid, r_reason, _ = validate_persona_output(candidate)
                if valid:
                    return candidate
                logger.warning("Regenerated response at roast 0 also failed validation (%s); falling back to neutral line", r_reason)
        except Exception as e:
            logger.warning("Failed to regenerate answer at roast 0: %s", e)

        return NEUTRAL_VALIDATOR_FALLBACKS.get(session_language, NEUTRAL_VALIDATOR_FALLBACKS["english"])

    def _parse_response(self, text: str) -> dict | None:
        """Parse the model's JSON response. Strips markdown fences if present."""
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            recovered = extract_json_object(cleaned)
            if recovered is None:
                logger.warning("Model answer was not JSON (length=%d); used as plain text", len(cleaned))  # never the text
            return recovered
