from __future__ import annotations

import asyncio
import json
import logging

from app.core.exceptions import LLMGenerationError
from app.services.pipeline.query_preprocessing_service import QueryLLMService
from app.prompts.questionGeneration import QUESTION_GEN_SYSTEM_PROMPT
logger = logging.getLogger(__name__)


MAX_CONCURRENT_QUESTION_CALLS = 5


def _build_user_prompt(chunk_text: str) -> str:
    return f'Chunk:\n"""\n{chunk_text}\n"""\n\nReturn the JSON array of questions now.'


def _parse_questions(raw_text: str | None) -> list[str]:
    if not raw_text:
        return []

    text = raw_text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("Question generation returned non-JSON output: %r", raw_text[:200])
        return []

    if not isinstance(parsed, list):
        return []

    return [str(q).strip() for q in parsed if str(q).strip()]


async def _generate_for_one(
    llm_service: QueryLLMService,
    chunk_text: str,
    semaphore: asyncio.Semaphore,
) -> list[str]:

    async with semaphore:
        try:
            raw_text = await llm_service.generate(
                query=chunk_text,
                system_prompt=QUESTION_GEN_SYSTEM_PROMPT,
            )

            if raw_text is None:
                raise LLMGenerationError(
                    "Failed to generate questions for chunk"
                )

            questions = _parse_questions(raw_text)

            if not questions:
                raise LLMGenerationError(
                    "LLM generated no questions for chunk"
                )

            return questions

        except LLMGenerationError:
            raise

        except Exception as e:
            logger.exception("Error generating questions for chunk")
            raise LLMGenerationError(
                "Failed to generate questions for chunk"
            ) from e


async def generate_questions_for_chunks(
    llm_service: QueryLLMService, chunk_texts: list[str]
) -> list[list[str]]:
    """
    Generates retrieval questions for every chunk concurrently (bounded by
    MAX_CONCURRENT_QUESTION_CALLS), preserving input order in the output.
    """
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_QUESTION_CALLS)
    tasks = [_generate_for_one(llm_service, text, semaphore) for text in chunk_texts]
    return await asyncio.gather(*tasks)