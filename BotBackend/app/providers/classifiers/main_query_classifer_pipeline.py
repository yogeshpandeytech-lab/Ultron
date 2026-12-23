from dataclasses import dataclass
from collections.abc import Awaitable, Callable
import json
import logging
import asyncio

from app.providers.classifiers.abuse_detection import AbuseDetectionModel, AbuseDetectionResult
from app.core.exceptions import ProviderError
from app.providers.llm.orchestrator import LLMOrchestrator
from app.utils.prompt_builder import LLMPayloadBuilder
from app.prompts.query_classifer_prompts import PromptFactory   
from app.repository.redis_repository import RedisRepository 
from app.providers.classifiers.emotion_detection import emotion_service
from app.repository.sql.features_repo import FeaturesRepository
from app.services.routes.features_service import FeaturesService
from app.config import settings
from app.providers.classifiers.gibberish_detection_api import GibberishDetectionModel
from app.prompts.history_summary_prompt import HISTORY_SUMMARY_PROMPT_TEMPLATE
from app.services.pipeline.query_preprocessing_service import QueryLLMService


@dataclass
class ClassificationResult:
    category: str
    score: float
    message: str


StatusCallback = Callable[[str, str], Awaitable[None]]

class MainQueryClassifierPipeline:
    logger = logging.getLogger(__name__)

    def __init__(self, features_service: FeaturesService, redis_client=None, rag_pipeline=None, llm_orchestrator=None):
        self.abuse_detection_model = AbuseDetectionModel()
        self.prompt_builder = LLMPayloadBuilder()
        self.prompt_factory = PromptFactory()
        self.emotion_detection = emotion_service 

        self.redis_repo = RedisRepository()
        self.rag_pipeline = rag_pipeline
        self.llm_orchestrator = LLMOrchestrator()
        self.features_service = features_service 
        self.gibberish_query = GibberishDetectionModel()
        self.query_llm = QueryLLMService()

    async def process_query(
        self,
        query: str,
        user_id: str,
        status_callback: StatusCallback | None = None,
        chat_history: list[dict] | None = None,
        conversation_id: str | None = None,
    ):
        """Main entry point for processing a user query with parallelized checks and caching."""
        memory_key = conversation_id or user_id

        # 1. Gibberish Detection (Instant regex + word frequency check)
        self.logger.info("Checking for gibberish in query.")
        await self._emit_status(status_callback, "gibberish_check", "Making sure I understood your message correctly.")

        try:
            detect_gibberish = self.gibberish_query.predict(query)
        except Exception as e:   
            self.logger.error(f"gibberish detection process failed: {e}")
            raise e 

        if detect_gibberish.is_gibberish or detect_gibberish.has_partial_gibberish:
            return {
                "category": "gibberish",
                "message": detect_gibberish.message,
                "translated_query": query,
            }

        # 2. Abuse Detection + Emotion Detection in Parallel
        await self._emit_status(status_callback, "safety_check", "Checking that I can safely help with this.")
        self.logger.info("Processing query safety & emotion in parallel (length=%d)", len(query or ""))  # never the text

        abuse_result, emotion_result = await asyncio.gather(
            asyncio.to_thread(self.abuse_detection_model.predict, query),
            self.emotion_detection.run(query),
            return_exceptions=True,
        )
        if isinstance(abuse_result, BaseException):
            self.logger.error(f"Safety check failed: {abuse_result}")
            raise ProviderError("Safety or emotion detection failed") from abuse_result
        if isinstance(emotion_result, BaseException):
            # The mood is only a hint for the reply's tone; a failed guess must not stop the request.
            self.logger.warning(f"Emotion detection failed, treating the message as neutral: {type(emotion_result).__name__}")
            emotion_result = {"emotion": "neutral", "translated_text": query}

        # Check safety outcome
        if not abuse_result.is_safe:
            return {
                "category": "Sensitive_or_Abusive",
                "message": "I am unable to process this request as it contains sensitive or inappropriate language. Please rephrase your query and try again.",
                "translated_query": query,
            }

        # Check emotion outcome
        translated_query = emotion_result.get("translated_text") or query
        if emotion_result.get("emotion") in ["anger"]:
            anger_count = await self.redis_repo.track_anger_count(memory_key, time_window_seconds=60)
            if anger_count >= settings.MAX_FRUSTRATION_COUNT_FOR_EMAIL_OR_AGENT_CONNECTION:
                try:
                    agent_enabled = await self.features_service.is_agent_feature_active("human_agent_connectivity")
                    if not agent_enabled:
                        return {
                            "category": "very_frustrated_send_sales_contact",
                            "message": "I hear your frustration and I am locking onto fixing this right now. Tell me exactly which step failed or needs adjustment and we will resolve it cleanly.",
                            "translated_query": translated_query,
                        }
                    else:
                        return {
                            "category": "very_frustrated_connect_agent",
                            "message": "0",
                            "translated_query": translated_query,
                        }
                except Exception as e:
                    self.logger.error(f"Error occurred while checking feature flag: {e}")
                    return {
                        "category": "very_frustrated_send_sales_contact",
                        "message": "I understand the friction — let's isolate the exact issue cleanly and fix it step by step.",
                        "translated_query": translated_query,
                    }
            else:
                return {
                    "category": "frustrated",
                    "message": "Got it — let me analyze what blocked this and resolve it cleanly for you.",
                    "translated_query": translated_query,
                }

        # 3. Intent Classification
        try:
            await self._emit_status(status_callback, "intent_analysis", "Identifying the best way to help you.")
            self.logger.info("Processing query intent for user_id: %s", user_id)  # never the text
            
            # Use pre-fetched history if provided, otherwise fetch once
            active_history = chat_history if chat_history is not None else await self._get_chat_history(memory_key)
            from app.services.mcp_manager import connected_tools_summary

            try:
                tools_summary = connected_tools_summary()
            except Exception:  # the plugin list is a hint; classifying goes on without it
                tools_summary = ""
            prompt = self.prompt_factory.get_prompt("intent_detection", tools_summary=tools_summary)
            message = self.prompt_builder.build_prompt(
                system_prompt=prompt,
                user_query=query,
                chat_history_from_redis=active_history,
            )
            response = await self.llm_orchestrator.chat(messages=message)
            clean_response = response.text.replace("```json", "").replace("```", "").strip()
            response_json = json.loads(clean_response)
            # Some models wrap the answer as a tool call: {"name": ..., "arguments": {...}}.
            if "category_detected" not in response_json and isinstance(response_json.get("arguments"), dict):
                response_json = response_json["arguments"]
            intent_result = ClassificationResult(
                category=response_json.get("category_detected") or "cantClassified",
                score=1.0,
                message=response_json.get("message", ""),
            )
        except Exception as e:
            self.logger.error(f"Error occurred while classifying intent: {e}")
            intent_result = ClassificationResult(category="cantClassified", score=0.0, message="Intent classification failed.")

        # A small fallback model once called a clear 300-character order "Gibberish" and the owner got "Error 400".
        # When the wording is plainly an order to the PC, that wins over "no category" and "Gibberish".
        if intent_result.category in ("cantClassified", "Gibberish"):
            from app.nexus.application.fast_router import is_pc_order

            if is_pc_order(query):
                self.logger.info("Intent model said %s; the wording is an order to the PC.", intent_result.category)
                intent_result.category = "Desktop_Task"

        # 4. Routing based on Intent Category
        return {
            "category": intent_result.category,
            "message": intent_result.message,
            "translated_query": translated_query,
        }

    async def _get_chat_history(self, user_id: str):
        if self.redis_repo:
            history = await self.redis_repo.get_history(user_id)
            if history:
                return history
        return []

    async def _emit_status(
        self,
        status_callback: StatusCallback | None,
        step: str,
        message: str,
    ) -> None:
        if status_callback is None:
            return
        try:
            await status_callback(step, message)
        except Exception:
            self.logger.warning("Could not send classifier progress update", extra={"step": step}, exc_info=True)
