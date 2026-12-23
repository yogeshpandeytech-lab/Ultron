import asyncio
import json
import logging
import re
from app.services import task_followup
from app.services.routes.google_question import asks_about_google_data as _asks_about_google_data
from collections.abc import Awaitable, Callable
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.email_review_tokens import generate_review_token
from app.core.embedding_model import get_embedder
from app.core.pipeline_telemetry import emit_pipeline_stage
from app.core.reranker_model import get_reranker
from app.core.sanitizer import describe_masking, mask_secrets
from app.prompts.history_summary_prompt import HISTORY_SUMMARY_PROMPT_TEMPLATE
from app.prompts.query_rewrite_decompose_prompt import (
    REWRITE_DECOMPOSE_SYSTEM_PROMPT_TEMPLATE,
)
from app.providers.classifiers.main_query_classifer_pipeline import (
    MainQueryClassifierPipeline,
)
from app.providers.email.factory import make_email_provider
from app.providers.llm.orchestrator import LLMOrchestrator
from app.providers.web_search.web_search_provider import WebSearchProvider
from app.repository.qdrant_repository import QdrantRepository
from app.repository.redis_repository import RedisRepository
from app.repository.sql.chat_repo import ChatRepository
from app.repository.sql.client_repo import ClientRepository
from app.repository.sql.email_repo import EmailRepository
from app.schemas.chat import ChatMessageDetail, RetrievedChunk, TurnResponse
from app.services.pipeline.answer_service import AnswerService
from app.services.pipeline.query_preprocessing_service import QueryLLMService
from app.services.pipeline.retrieval_service import RetrievalService
from app.services.routes.features_service import FeaturesService
from app.services.routes.send_email_service import EmailService
from app.services.memory.deterministic_memory import DeterministicContactMemoryService
from app.persona import (
    PersonaLanguage,
    PersonaMood,
    PersonaSettings,
    build_persona_prompt,
    is_safe_word_triggered,
    route_mood_from_emotion,
)
from app.utils.text_checks import is_plain_calculation, solve_calculation

logger = logging.getLogger(__name__)

StatusCallback = Callable[[str, str], Awaitable[None]]

_QUERY_LIST_PATTERN = re.compile(
    r'^\[\s*"(?:[^"\\]|\\.)*"(?:\s*,\s*"(?:[^"\\]|\\.)*")*\s*\]$',
    re.DOTALL,
)


from app.services import live_memory
from app.services.live_memory import remember

def _plugin_named_in(query: str) -> bool:
    """True when the owner names a connected plugin ("fetch plugin se ..."): that is a tool job, not a
    question for the documents, even if the intent classifier fails."""
    try:
        from app.services.mcp_manager import named_plugins

        plugins = named_plugins(query)
    except Exception as exc:
        logger.warning("Could not check for a named plugin: %s: %s", type(exc).__name__, exc)
        return False
    if plugins:
        logger.info("Owner named plugin(s) %s: running it as a task", ", ".join(plugins))
    return bool(plugins)


# Classifier answers that only mean "answer it in words"; a named plugin or a web address turns them into a tool job.
# Safety and frustration categories are never overridden.
_ANSWER_CATEGORIES = {None, "cantClassified", "General_QA", "Knowledge_RAG", "Web_Search", "Business_related", "SmallTalk"}

_WEB_ADDRESS = re.compile(r"https?://\S+|\bwww\.\S+\.\S+", re.IGNORECASE)


def _mentions_web_address(query: str) -> bool:
    """A web address in a chat message means the page itself is wanted; the saved documents never hold it,
    so it is a tool job (fetch / browser) even when no plugin is named."""
    return bool(_WEB_ADDRESS.search(query or ""))


# Something on this computer to make or open: a file, a folder or an app, with a verb that acts on it.
_COMPUTER_THING = re.compile(
    r"\b(?:file|folder|notepad|excel|word|powerpoint|calculator|explorer|pdf)\b|\.(?:txt|docx?|xlsx?|pdf|csv)\b",
    re.IGNORECASE,
)
_ACT_ON_IT = re.compile(
    r"\b(?:save|create|make|write|open|launch|bana(?:o|do|na)?|likh(?:o|do)?|khol(?:o|do|na)?|rakh(?:o|do)?)\b",
    re.IGNORECASE,
)

_HOW_TO_QUESTION = re.compile(
    r"\b(?:kaise|kese|kyun|kya hota|kya hai|how (?:to|do|does|can)|what is|why)\b",
    re.IGNORECASE,
)


def _asks_for_desktop_action(query: str) -> bool:
    """"...summary ko file mein save karo, phir Notepad mein kholo": the answer alone does not finish it, so it
    goes to the task loop, which can search the web and then write and open the file."""
    text = query or ""
    if _HOW_TO_QUESTION.search(text):
        return False  # "python mein file kaise open karte hain?" wants an explanation, not an action
    return bool(_COMPUTER_THING.search(text) and _ACT_ON_IT.search(text))


# Tasks started from chat that wait for the owner: their outcome goes back into the chat thread.
CHAT_STARTED_PLANS: dict[str, str] = {}


async def post_outcome_to_chat(plan_id: str, outcome: dict) -> None:
    """After an approval or answer in the app, show what happened in the chat that started the task."""
    user_id = CHAT_STARTED_PLANS.pop(str(plan_id), None)
    if user_id is None or not isinstance(outcome, dict):
        return
    text = str(outcome.get("message") or outcome.get("summary") or outcome.get("facts_message") or "").strip()
    if not text:
        return
    try:
        from app.communication.websocket_manager import websocket_manager

        await websocket_manager.send_to_user(user_id, {"type": "result", "data": {"answer": text}}, channel="chat")
    except Exception as exc:
        logger.warning("Could not post the task outcome to chat: %s", type(exc).__name__)


class ChatService:
    """
    Orchestrates the full chat pipeline:
    query -> rewrite/decompose -> retrieve -> rerank -> neighbor expansion -> answer generation
    Optimized for high concurrency, zero-external-API latency, and non-blocking I/O.
    """

    def __init__(self, 
                classifier_pipeline: MainQueryClassifierPipeline, 
                chat_repo: ChatRepository,
                email_repo: EmailRepository,
                client_repo: ClientRepository,
                features_service: "FeaturesService",
                nexus_orchestrator=None,
                ):
        self.query_llm = QueryLLMService()
        self._chat_repo = chat_repo
        self._email_repo = email_repo
        self._client_repo = client_repo
        self.features_service = features_service
        self.orchestrator = LLMOrchestrator()
        self.redis_repo = RedisRepository()
        self.reranker = get_reranker()
        
        # Share a single Qdrant repository instance across services
        self.qdrant_repo = QdrantRepository()
        self.retrieval = RetrievalService(embedder=get_embedder(), qdrant_repo=self.qdrant_repo)
        
        self.answer_service = AnswerService()
        self.email_service = EmailService(provider=make_email_provider())
        self.classifier_pipeline = classifier_pipeline
        self.web_search = WebSearchProvider()
        self.memory_service = DeterministicContactMemoryService()
        self.nexus_orchestrator = nexus_orchestrator

    @staticmethod
    async def _send_task_event_to_app(user_id: str, res: dict) -> None:
        """The app follows a task on its nexus channel, but a task started from chat returns its events to
        the chat only. Send them to the app too: a waiting task needs the app's Approve/answer box, and a
        finished one must clear the app's "Task in progress" bar."""
        event_type = str(res.get("type") or "")
        if not event_type.startswith("nexus.task."):
            return
        if event_type in ("nexus.task.waiting_confirmation", "nexus.task.clarification") and res.get("plan_id"):
            CHAT_STARTED_PLANS[str(res["plan_id"])] = str(user_id)
        try:
            from app.communication.websocket_manager import websocket_manager
            from app.services import approval_voice

            question = approval_voice.prepare(res)  # waiting for approval: ask aloud too, then listen
            await websocket_manager.send_to_user(str(user_id), res, channel="nexus")
            await approval_voice.speak(str(user_id), question)
        except Exception as exc:
            logger.warning("Could not send the chat task's event to the app: %s", type(exc).__name__)

    async def _execute_desktop_task(self, *, user_id: str, query: str, speak_result: bool = True) -> dict:
        """Invoke NexusOrchestrator for Desktop_Task intents with clean structured fallback."""
        orchestrator = self.nexus_orchestrator
        if orchestrator is None:
            try:
                from app.api.v1.nexus import _orchestrator
                orchestrator = _orchestrator
            except Exception as exc:
                logger.warning("NexusOrchestrator unavailable for Desktop_Task: %s", type(exc).__name__)
                orchestrator = None

        if orchestrator is not None:
            try:
                res = await orchestrator.plan_and_execute_task(user_id=user_id, query=query)
                if isinstance(res, dict):
                    task_followup.remember_task(user_id, query, res)  # so "retry" / "send it" can continue it
                    if speak_result:
                        from app.services import task_voice

                        # A short spoken "ho gaya" / "nahi ho paaya, wajah ..." for a task typed in chat.
                        asyncio.create_task(task_voice.say_result(query.split(task_followup.FOLLOW_UP_MARK)[0], res))
                    await self._send_task_event_to_app(user_id, res)
                    await remember(user_id, "chat", query, res)
                    return res
            except Exception as exc:
                logger.warning("Desktop_Task execution via NexusOrchestrator failed: %s", type(exc).__name__)
                return {
                    "type": "nexus.error",
                    "status": "failed",
                    "summary": f"Could not execute desktop task: {exc}",
                }

        return {
            "type": "nexus.task.unavailable",
            "status": "unavailable",
            "summary": "Desktop orchestrator is currently unavailable.",
        }

    async def _safe_save_chat_turn(self, user_id: int, query: str, answer: str) -> None:
        try:
            from app.db.session import SessionMaker
            async with SessionMaker() as session:
                repo = ChatRepository(session)
                await repo.save_chat_turn(user_id, query, answer)
        except Exception as e:
            logger.error(f"Failed to persist SQL chat turn for user={user_id}: {e}")

    def _dispatch_background_persist(
        self,
        memory_key: str,
        user_id: str | int,
        query: str,
        answer: str,
        skip_summarize: bool = False,
    ) -> None:
        """Saves turn to Redis and MSSQL asynchronously in background to avoid blocking response delivery."""
        async def _persist_job():
            try:
                tasks = [
                    self.redis_repo.add_turns(
                        memory_key,
                        [
                            {"role": "user", "content": query},
                            {"role": "assistant", "content": answer},
                        ],
                    )
                ]
                if user_id and str(user_id).isdigit():
                    tasks.append(self._safe_save_chat_turn(int(user_id), query, answer))
                await asyncio.gather(*tasks, return_exceptions=True)
                if not skip_summarize:
                    await self._maybe_summarize_history(memory_key)
            except Exception as e:
                logger.error(f"Background persistence failed for user={user_id}: {e}")

        asyncio.create_task(_persist_job())

    async def handle_message(
        self,
        user_id: str,
        query: str,
        db: AsyncSession,
        conversation_id: str | None = None,
        status_callback: StatusCallback | None = None,
        image_base64: str | None = None,
        reply_is_spoken: bool = False,  # a voice turn speaks its whole reply itself: no extra spoken result line
    ) -> TurnResponse:
        clean_query, spans = mask_secrets(query)
        masking_note = describe_masking(spans) if spans else None
        query = clean_query
        memory_key = conversation_id or user_id
        try:
            from app.services.operator_rules_service import get_operator_rules_service
            get_operator_rules_service().learn_from_interaction(query, source="chat")
        except Exception:
            logger.debug("Operator rule learning from chat skipped", exc_info=True)

        # ----------------------------------------------------
        # DETERMINISTIC LOCAL MEMORY (Zero Cloud LLM Leakage)
        # ----------------------------------------------------
        memory_response = await self.memory_service.process_chat_message(
            user_id=user_id,
            query=query,
            db=db,
            memory_key=memory_key,
        )
        if memory_response is not None:
            memory_response.masking_note = masking_note
            # Check daily birthday nudge once per person per day
            nudge = await self.memory_service.check_daily_birthday_nudge(
                db, int(user_id) if str(user_id).isdigit() else 1
            )
            if nudge and nudge not in (memory_response.answer or ""):
                memory_response.answer = f"{nudge}\n\n{memory_response.answer}"

            # Deterministic memory privacy invariant:
            # Memory turns ("yaad rakh", "note:", "bhool ja", etc. and answers containing personal data)
            # must NEVER be stored in plain text in chat.user_bot_chat or Redis history.
            self._dispatch_background_persist(
                memory_key,
                user_id,
                "[memory command]",
                "[memory command completed]",
                skip_summarize=True,
            )
            return memory_response

        # A plain sum is worked out here: exact, instant, and needs no model.
        sum_answer = None if image_base64 else solve_calculation(query)
        if sum_answer:
            self._dispatch_background_persist(memory_key, user_id, query, sum_answer, skip_summarize=True)
            return TurnResponse(masking_note=masking_note, query=query, translated_query=query, answer=sum_answer)

        # ----------------------------------------------------
        # THE EYES: Vision Screen Observation Processing
        # ----------------------------------------------------
        if image_base64:
            await self._emit_status(status_callback, "vision_analysis", "Analyzing screen observation via NEXUS Vision core.")
            vision_answer = await self.query_llm.generate_vision(query, image_base64)
            if vision_answer:
                self._dispatch_background_persist(
                    memory_key,
                    user_id,
                    f"[Screen Observation Attached] {query}",
                    vision_answer,
                )

                return TurnResponse(
                    masking_note=masking_note,
                    query=query,
                    translated_query=query,
                    answer=vision_answer,
                    media={"images": [{"title": "Operator Screen Observation", "url": "data:image/jpeg;base64," + image_base64[:60] + "..."}]},
                )

        try:
            pipe_id = conversation_id or f"chat-{user_id}"
            await emit_pipeline_stage(
                user_id=str(user_id),
                task_id=pipe_id,
                task_type="chat",
                node="ingress",
                label="API & Request Validation",
                subtitle="Chat message sanitized & authenticated",
                route="Chat / RAG Pipeline",
                status="done",
                node_pct=100,
                overall_pct=15,
            )
            await self._emit_status(status_callback, "received", "I received your message. Let me look into that.")
            logger.info("user query arrived (length=%d)", len(query))

            # ULTRON asked "save Neeraj as a contact?": a typed yes/no answers that, nothing else runs.
            from app.services.contact_learner import answer_contact_question

            contact_reply = await answer_contact_question(user_id, query)
            if contact_reply is not None:
                self._dispatch_background_persist(memory_key, user_id, query, contact_reply)
                return TurnResponse(masking_note=masking_note, query=query, translated_query=query, answer=contact_reply)

            # ----------------------------------------------------
            # Prefetch history & summary from Redis concurrently with classification
            # ----------------------------------------------------
            history_summary_task = asyncio.gather(
                self.redis_repo.get_history(memory_key),
                self.redis_repo.get_summary(memory_key),
                return_exceptions=True,
            )

            translated_query = query
            trans_query = query
            category = None
            detected_category = None

            try:
                await emit_pipeline_stage(
                    user_id=str(user_id),
                    task_id=pipe_id,
                    task_type="chat",
                    node="classifier",
                    label="Query Classifier & Safety",
                    subtitle="Detecting intent, language & safety...",
                    route="Chat / RAG Pipeline",
                    status="running",
                    node_pct=50,
                    overall_pct=30,
                )
                await self._emit_status(status_callback, "intent_detection", "Understanding what you need help with.")
                
                # Await history in time for classification prompt construction
                hist_res, sum_res = await history_summary_task
                history = hist_res if isinstance(hist_res, list) else []
                summary = sum_res if isinstance(sum_res, str) else None

                category = await self.classifier_pipeline.process_query(
                    query,
                    user_id,
                    status_callback=status_callback,
                    chat_history=history,
                    conversation_id=conversation_id,
                )
                detected_category = category.get("category") if category else None
                if detected_category in _ANSWER_CATEGORIES and (
                    _plugin_named_in(query)
                    or _mentions_web_address(query)
                    or _asks_for_desktop_action(query)
                    or _asks_about_google_data(query)
                    # "wahi dobara karo", "maine pehle kya kaha tha": the task loop reads the live memory.
                    or live_memory.refers_to_earlier(query)
                ):
                    detected_category = "Desktop_Task"
                translated_query = category.get("translated_query") or query
                trans_query = translated_query

                await emit_pipeline_stage(
                    user_id=str(user_id),
                    task_id=pipe_id,
                    task_type="chat",
                    node="classifier",
                    label="Query Classifier & Safety",
                    subtitle=f"Intent: {detected_category or 'General_QA'}",
                    route="Chat / RAG Pipeline",
                    status="done",
                    node_pct=100,
                    overall_pct=42,
                )

                if live_memory.asks_about_earlier(query):
                    # Answered from the live memory itself: exact requests and local times, no model guessing.
                    earlier = await live_memory.recent(user_id, limit=60)
                    reply_msg = live_memory.describe_recent(earlier, live_memory.wanted_count(query))
                    self._dispatch_background_persist(memory_key, user_id, query, reply_msg)
                    await remember(user_id, "chat", query, reply_msg)
                    return TurnResponse(
                        masking_note=masking_note,
                        query=query,
                        translated_query=translated_query,
                        rewritten_query=None,
                        answer=reply_msg,
                        chunks=None,
                    )

                task_query = query  # what the PC task gets; the chat keeps showing the owner's own words
                follow_up = task_followup.follow_up_goal(user_id, query)
                if follow_up:
                    # "retry", "send message" right after an unfinished task: continue that task, not RAG.
                    logger.info("Short follow-up continues the owner's unfinished task")
                    detected_category, task_query = "Desktop_Task", follow_up

                if detected_category == "Desktop_Task":
                    await emit_pipeline_stage(
                        user_id=str(user_id),
                        task_id=pipe_id,
                        task_type="task",
                        node="orchestrator",
                        label="NEXUS Orchestrator",
                        subtitle="Executing desktop / tool task...",
                        route="Desktop Automation",
                        status="running",
                        node_pct=65,
                        overall_pct=70,
                    )
                    await self._emit_status(status_callback, "desktop_task", "Routing desktop action to NEXUS orchestrator...")
                    desktop_res = await self._execute_desktop_task(user_id=str(user_id), query=task_query, speak_result=not reply_is_spoken)
                    reply_msg = str(
                        desktop_res.get("summary")
                        or desktop_res.get("message")
                        or desktop_res.get("result")
                        or "Desktop task processed by NEXUS."
                    )
                    await emit_pipeline_stage(
                        user_id=str(user_id),
                        task_id=pipe_id,
                        task_type="task",
                        node="delivery",
                        label="Live Delivery",
                        subtitle="Desktop task completed",
                        route="Desktop Automation",
                        status="done",
                        node_pct=100,
                        overall_pct=100,
                    )
                    self._dispatch_background_persist(memory_key, user_id, query, reply_msg)
                    return TurnResponse(
                        masking_note=masking_note,
                        query=query,
                        translated_query=translated_query,
                        rewritten_query=None,
                        answer=reply_msg,
                        chunks=None,
                        media={"nexus_task": desktop_res},
                    )

                if detected_category in (
                    "Business_related",
                    "cantClassified",
                    "OutOfDomain",
                    "Knowledge_RAG",
                    "Web_Search",
                    "General_QA",
                    "Greeting",
                    "SmallTalk",
                ):
                    await self._emit_status(status_callback, "intent_detected", "Analyzing and preparing your response.")
                else:
                    # Guarded early return ONLY for blocked/gibberish/critical escalation
                    logger.debug(f"Detected guarded category {detected_category}, returning early")
                    await self._emit_status(status_callback, "intent_response", "Response ready.")
                    reply_msg = category.get("message") if category else "Could you clarify what you need help with?"

                    await emit_pipeline_stage(
                        user_id=str(user_id),
                        task_id=pipe_id,
                        task_type="chat",
                        node="delivery",
                        label="Live Delivery",
                        subtitle=f"Handled ({detected_category})",
                        route="Safety Guard",
                        status="done",
                        node_pct=100,
                        overall_pct=100,
                    )
                    self._dispatch_background_persist(memory_key, user_id, query, reply_msg)

                    return TurnResponse(
                    masking_note=masking_note,
                        query=query, 
                        translated_query=translated_query, 
                        rewritten_query=None,
                        answer=reply_msg,
                        chunks=None,
                    )
            except Exception as e:
                logger.error(f"Error occurred while classifying query: {e}")
                await self._emit_status(status_callback, "intent_fallback", "I will continue by searching for the best answer.")
                # Ensure history and summary are resolved in fallback path
                if not history:
                    try:
                        hist_res, sum_res = await history_summary_task
                        history = hist_res if isinstance(hist_res, list) else []
                        summary = sum_res if isinstance(sum_res, str) else None
                    except Exception:
                        history, summary = [], None

            logger.info("category detected successfully", extra={"user_id": user_id, "category": detected_category})

            is_conversational_fast = detected_category in {"Greeting", "SmallTalk"}
            wants_web_search = (
                not is_conversational_fast
                and (
                    detected_category == "Web_Search"
                    or (category and category.get("wants_web_search"))
                    or any(keyword in trans_query.lower() for keyword in ["search the web", "web search", "latest news", "google this", "current price"])
                )
            )

            web_chunks = []
            local_chunks = []
            retrieved_chunks = []
            rewritten_query = trans_query

            if not is_conversational_fast:
                # Rewrite / Decompose query for retrieval
                await self._emit_status(status_callback, "query_rewrite", "Refining search phrases for maximum precision.")
                rewritten_query = self._sanitize_rewrite(await self._rewrite_query(trans_query, history), trans_query)

                if wants_web_search:
                    await emit_pipeline_stage(
                        user_id=str(user_id),
                        task_id=pipe_id,
                        task_type="chat",
                        node="rag",
                        label="Web Search + RAG",
                        subtitle="Fetching live internet & vector context...",
                        route="Hybrid Search + RAG",
                        status="running",
                        node_pct=45,
                        overall_pct=55,
                    )
                    await self._emit_status(status_callback, "retrieval", "Searching the live web and knowledge base.")
                    search_task = self.web_search.search(trans_query)
                    retrieval_task = self.retrieval.retrieve(rewritten_query)

                    search_res, ret_res = await asyncio.gather(search_task, retrieval_task, return_exceptions=True)

                    if isinstance(search_res, dict):
                        media_payload = search_res.get("media")
                        if search_res.get("summary"):
                            web_chunks.append(
                                RetrievedChunk(
                                    chunk_id="web_summary_0",
                                    doc_id="web_search",
                                    chunk_serial_no=0,
                                    text=f"[Live Web Summary]: {search_res['summary']}",
                                    score=0.99,
                                )
                            )
                        for idx, item in enumerate(search_res.get("results", [])[:5], start=1):
                            web_chunks.append(
                                RetrievedChunk(
                                    chunk_id=f"web_result_{idx}",
                                    doc_id="web_search",
                                    chunk_serial_no=idx,
                                    text=f"Title: {item.get('title')}\nSource: {item.get('url')}\nContent: {item.get('snippet')}",
                                    score=0.95 - (idx * 0.05),
                                )
                            )
                    elif isinstance(search_res, Exception):
                        logger.warning(f"Live web search failed: {search_res}")

                    if isinstance(ret_res, list):
                        retrieved_chunks = ret_res
                    elif isinstance(ret_res, Exception):
                        logger.error(f"Retrieval failed for visitor={user_id}: {ret_res}")
                else:
                    logger.info("retrieving related chunks from qdrant...")
                    await emit_pipeline_stage(
                        user_id=str(user_id),
                        task_id=pipe_id,
                        task_type="chat",
                        node="rag",
                        label="RAG Vector Matrix",
                        subtitle="Querying Qdrant + BGE-M3...",
                        route="Chat / RAG Pipeline",
                        status="running",
                        node_pct=45,
                        overall_pct=55,
                    )
                    try:
                        await self._emit_status(status_callback, "retrieval", "Searching the knowledge base.")
                        retrieved_chunks = await self.retrieval.retrieve(rewritten_query)
                    except Exception as e:
                        logger.error(f"Retrieval failed for visitor={user_id}: {e}")
                        retrieved_chunks = []

                    # Fallback to web search if no local chunks were found (a sum needs no sources)
                    if not retrieved_chunks and not is_plain_calculation(trans_query):
                        try:
                            await self._emit_status(status_callback, "web_search", "No local documents found. Searching the live web.")
                            search_res = await self.web_search.search(trans_query)
                            media_payload = search_res.get("media")
                            if search_res.get("summary"):
                                web_chunks.append(
                                    RetrievedChunk(
                                        chunk_id="web_summary_0",
                                        doc_id="web_search",
                                        chunk_serial_no=0,
                                        text=f"[Live Web Summary]: {search_res['summary']}",
                                        score=0.99,
                                    )
                                )
                            for idx, item in enumerate(search_res.get("results", [])[:5], start=1):
                                web_chunks.append(
                                    RetrievedChunk(
                                        chunk_id=f"web_result_{idx}",
                                        doc_id="web_search",
                                        chunk_serial_no=idx,
                                        text=f"Title: {item.get('title')}\nSource: {item.get('url')}\nContent: {item.get('snippet')}",
                                        score=0.95 - (idx * 0.05),
                                    )
                                )
                        except Exception as err:
                            logger.warning(f"Web search fallback failed: {err}")

                if retrieved_chunks:
                    logger.info("reranking retrieved chunks...")
                    await self._emit_status(status_callback, "reranking", "Evaluating the most relevant information.")
                    try:
                        reranked_chunks = await self.reranker.rerank(
                            query=" ".join(rewritten_query) if isinstance(rewritten_query, list) else rewritten_query,
                            chunks=retrieved_chunks,
                            top_k=settings.RERANKER_TOP_K_LIMIT
                        )
                    except Exception as e:
                        logger.error(f"Reranking failed for visitor={user_id}: {e}")
                        reranked_chunks = retrieved_chunks[:settings.RERANKER_TOP_K_LIMIT]

                    # Neighbor chunk fetching
                    top_2_chunks = self._get_top_n_chunks(reranked_chunks, n=settings.TOP_K_MOST_MATCHED_CHUNK_LIMIT)
                    tasks = [
                        self.qdrant_repo.get_neighbor_chunks_by_serial_no(
                            doc_id=chunk.doc_id,
                            serial_no=chunk.chunk_serial_no,
                            window=1,
                        )
                        for chunk in top_2_chunks
                    ]
                    nested = await asyncio.gather(*tasks, return_exceptions=True)
                    neighbor_chunks = []
                    for res in nested:
                        if isinstance(res, list):
                            neighbor_chunks.extend(res)
                    local_chunks = self._dedupe_chunks(reranked_chunks + neighbor_chunks)
                await emit_pipeline_stage(
                    user_id=str(user_id),
                    task_id=pipe_id,
                    task_type="chat",
                    node="rag",
                    label="Web Search + RAG" if wants_web_search else "RAG Vector Matrix",
                    subtitle=f"{len(local_chunks)} local + {len(web_chunks)} web signals",
                    route="Hybrid Search + RAG" if wants_web_search else "Chat / RAG Pipeline",
                    status="done",
                    node_pct=100,
                    overall_pct=68,
                )

            # Media attachments if available
            media_payload = locals().get("media_payload", None)

            # Persona prompt generation
            is_safe = is_safe_word_triggered(query)
            session_roast_override = None
            if is_safe:
                session_roast_override = 0
            if conversation_id:
                try:
                    session_roast_key = f"persona:session_roast:{user_id}:{conversation_id}"
                    if is_safe:
                        await self.redis_repo.redis.set(session_roast_key, "0", ex=3600)
                    else:
                        cached = await self.redis_repo.redis.get(session_roast_key)
                        if cached is not None:
                            session_roast_override = int(cached)
                except Exception as exc:
                    logger.error("Failed to access session roast in redis: %s", type(exc).__name__)

            detected_emotion = category.get("emotion") if isinstance(category, dict) else "neutral"
            mood = route_mood_from_emotion(detected_emotion or "neutral")
            persona_settings = await self._get_persona_settings(user_id, db)
            persona_prompt = build_persona_prompt(
                settings=persona_settings,
                mood=mood,
                session_roast_override=session_roast_override,
            )

            # Build final prompt & generate answer
            chunks = web_chunks + local_chunks
            logger.info("putting together answer...")
            await emit_pipeline_stage(
                user_id=str(user_id),
                task_id=pipe_id,
                task_type="chat",
                node="llm",
                label="LLM Core & Persona",
                subtitle="Generating dynamic ULTRON response...",
                route="Chat / RAG Pipeline",
                status="running",
                node_pct=55,
                overall_pct=82,
            )
            await self._emit_status(status_callback, "answer_generation", "Putting together a clear answer for you.")
            
            result = await self.answer_service.generate_answer(
                query,
                chunks,
                history,
                summary,
                persona_prompt=persona_prompt,
                persona_settings=persona_settings,
                session_language=persona_settings.primary_language.value if hasattr(persona_settings.primary_language, 'value') else str(persona_settings.primary_language),
            )
            await emit_pipeline_stage(
                user_id=str(user_id),
                task_id=pipe_id,
                task_type="chat",
                node="llm",
                label="LLM Core & Persona",
                subtitle="Response synthesized",
                route="Chat / RAG Pipeline",
                status="done",
                node_pct=100,
                overall_pct=94,
            )

            # Check if LLM signalled agent-support agreement
            if result["answer"] == "Agent_support":
                await self._emit_status(status_callback, "agent_support", "Checking the best way to connect you with our team.")
                agent_message = await self._handle_agent_support_request(user_id)
                
                self._dispatch_background_persist(memory_key, user_id, query, agent_message)

                return TurnResponse(
                    masking_note=masking_note,
                    query=query, 
                    translated_query=translated_query, 
                    rewritten_query=rewritten_query,
                    answer=agent_message,
                    chunks=None,
                    media=media_payload,
                )

            # Handle lead capture if detected
            if result["lead"] and not await self._already_captured(user_id):
                await self._emit_status(status_callback, "lead_capture", "Preparing the next step for your request.")
                await self._handle_lead(user_id, result["lead"], db)

            # Persist turns in background - does NOT delay user response
            self._dispatch_background_persist(memory_key, user_id, query, result["answer"])
            await remember(user_id, "chat", query, result["answer"])

            logger.info("response sent back", extra={"user_id": user_id})
            await emit_pipeline_stage(
                user_id=str(user_id),
                task_id=pipe_id,
                task_type="chat",
                node="delivery",
                label="Live Delivery",
                subtitle="Response delivered cleanly",
                route="Chat / RAG Pipeline",
                status="done",
                node_pct=100,
                overall_pct=100,
            )
            await self._emit_status(status_callback, "answer_ready", "Your answer is ready.")
            return TurnResponse(
                    masking_note=masking_note,
                query=query,
                translated_query=translated_query,
                rewritten_query=rewritten_query,
                answer=result["answer"],
                chunks=chunks,
                media=media_payload,
            )
        except Exception as e:
            logger.error(f"handle_message failed for visitor={user_id}: {e}", exc_info=True)
            raise 

    async def _emit_status(
        self,
        status_callback: StatusCallback | None,
        step: str,
        message: str,
    ) -> None:
        """Emit optional real-time progress without affecting the RAG outcome."""
        if status_callback is None:
            return
        try:
            await status_callback(step, message)
        except Exception:
            logger.warning("Could not send chat progress update", extra={"step": step}, exc_info=True)

    def _dedupe_chunks(self, chunks: list) -> list:
        """Dedupe by chunk_id, preserving first occurrence (reranked > neighbor)."""
        seen = set()
        deduped = []
        for chunk in chunks:
            if chunk.chunk_id in seen:
                continue
            seen.add(chunk.chunk_id)
            deduped.append(chunk)
        return deduped

    async def _rewrite_query(self, query: str, history: list[dict]) -> str:
        history_text = self._format_history(history)
        system_prompt = REWRITE_DECOMPOSE_SYSTEM_PROMPT_TEMPLATE.format(history=history_text, query=query)
        raw = await self.query_llm.generate(query, system_prompt)

        if raw is None:
            logger.warning("Query rewrite failed across all providers, using original query")
            return query
        return raw.strip()

    def _format_history(self, history: list[dict], summary: str = "") -> str:
        parts = []
        if summary:
            parts.append(f"[Earlier conversation summary]: {summary}")
        if not history:
            parts.append("(no recent messages)" if summary else "(no prior messages)")
        else:
            parts.extend(f"{turn['role']}: {turn['content']}" for turn in history)
        return "\n".join(parts)

    def _sanitize_rewrite(self, raw: str | None, fallback: str) -> list[str]:
        """Always returns a valid, non-empty list of query strings."""
        if not raw or raw.strip() in ("", "[]", "null", "None"):
            logger.warning("Rewrite output is empty or null, using fallback query")
            return [fallback]
        text = raw.strip()
        if text.startswith("["):
            if not _QUERY_LIST_PATTERN.match(text):
                logger.warning("Rewrite output doesn't match expected list shape (length=%d)", len(text))
                return [fallback]
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                logger.warning("Malformed JSON from rewrite LLM despite regex match (length=%d)", len(text))
                return [fallback]

            if isinstance(parsed, list) and all(isinstance(q, str) and q.strip() for q in parsed):
                return parsed
            logger.warning("Rewrite output parsed but had invalid contents (type=%s)", type(parsed).__name__)
            return [fallback]

        if text.startswith("{"):  # an object was not asked for, and raw JSON is not a search phrase
            logger.warning("Rewrite output is a JSON object, using fallback query")
            return [fallback]
        # Plain text is fine when it is one search phrase; a paragraph is the model explaining itself.
        if "\n" in text or len(text) > max(200, 2 * len(fallback)):
            logger.warning("Rewrite output is prose, not a search phrase (length=%d)", len(text))
            return [fallback]
        return [text]

    def _get_top_n_chunks(self, reranked_chunks: list, n: int = 2) -> list:
        """Return top-n chunks by rerank score, highest first."""
        if not reranked_chunks:
            return []
        top = sorted(reranked_chunks, key=lambda chunk: chunk.score, reverse=True)[:n]
        return top

    async def _already_captured(self, user_id: str) -> bool:
        return await self.redis_repo.is_lead_captured(user_id)

    async def _handle_agent_support_request(self, user_id: str) -> str:
        try:
            agent_enabled = await self.features_service.is_agent_feature_active(
                "human_agent_connectivity"
            )
        except Exception as e:
            logger.error(f"Failed to check agent feature flag for visitor={user_id}: {e}")
            agent_enabled = False

        if agent_enabled:
            return "0"  # frontend/consumer treats "0" as "connect to live agent"
        else:
            return (
                f"You can reach our team directly at "
                f"{settings.HUMAN_AGENT_EMAIL} "
                f"and they'll take it from there."
            )

    async def _handle_lead(self, user_id: str, lead: dict, db: AsyncSession) -> None:
        await self.redis_repo.save_lead(user_id, lead)
        email_row = None
        sales_email = settings.SALES_TEAM_EMAIL or settings.SMTP_USER
        sender_email = settings.SMTP_FROM_EMAIL or settings.SMTP_USER or "no-reply@nexus.local"
        try:
            email_row = await self._email_repo.save_email(
                email_text=lead.get("email_body") or "",
                user_id=int(user_id),
                email_to=sales_email or "unassigned@nexus.local",
                email_from=sender_email,
                intent="lead_capture",
                created_by="chatbot",
                email_status="pending",
            )
        except Exception as e:
            logger.error(f"Failed to save email row for visitor={user_id}: {e}")
        try:
            await self._client_repo.save_client(
                user_id=int(user_id),
                name=lead.get("name"),
                contact=lead.get("contact"),
                requirement=lead.get("requirement"),
            )
        except Exception as e:
            logger.error(f"Failed to save client for visitor={user_id}: {e}")
        
        button_text = None
        button_url = None
        if email_row is not None:
            token = generate_review_token(email_row.id)
            button_url = (
                f"{settings.PUBLIC_BASE_URL}/email/EmailReviewedBySales"
                f"?email_id={email_row.id}&token={token}"
            )
            button_text = "Mark as Reviewed"

        if not sales_email:
            logger.info("SALES_TEAM_EMAIL not configured; skipping lead notification email.")
            return

        try:
            await self.email_service.send_template(
                to=sales_email,
                subject=(
                    f"New Potential Client Lead: {lead.get('name')}"
                    if lead.get("name")
                    else "New Potential Client Lead"
                ),
                title="New Lead Captured",
                greeting="Hi Team,",
                body_lines=[lead.get("email_body") or f"A new lead was captured by {settings.ASSISTANT_NAME}."],
                highlight_items=None,
                button_text=button_text,
                button_url=button_url,
                preheader=None,
            )
            if email_row:
                await self._email_repo.update_status(email_row.id, "sent")
        except Exception as e:
            logger.error(f"Failed to send lead email for visitor={user_id}: {e}")
            if email_row:
                await self._email_repo.update_status(email_row.id, "failed")

    async def update_status(self, email_id: int, status: str) -> None:
        email = await self._email_repo.get_email_by_id(email_id)
        if email:
            email.email_status = status
            await self.session.flush()

    async def _maybe_summarize_history(self, user_id: str) -> None:
        try:
            turn_count = await self.redis_repo.get_turn_count(user_id)
            if turn_count <= settings.MAX_RAW_TURNS:
                return
            logger.info(f"turn count {turn_count} exceeded cap for user={user_id}, summarizing...")
            all_history = await self.redis_repo.get_history(user_id)
            existing_summary = await self.redis_repo.get_summary(user_id)

            keep_messages = settings.KEEP_RAW_TURNS * 2
            to_summarize = all_history[:-keep_messages]
            if not to_summarize:
                return

            system_prompt = HISTORY_SUMMARY_PROMPT_TEMPLATE.format(
                existing_summary=existing_summary or "(none yet)",
                turns=self._format_history(to_summarize),
            )
            new_summary = await self.query_llm.generate("summarize", system_prompt)

            if new_summary:
                await self.redis_repo.save_summary(user_id, new_summary.strip())
                await self.redis_repo.trim_to_latest_turns(user_id, settings.KEEP_RAW_TURNS)
            else:
                logger.warning(f"Summarization failed for user={user_id}, skipping trim")
        except Exception as e:
            logger.error(f"Background history summarization failed for user={user_id}: {e}")

    # MSSQL chat history queries
    async def get_chat_by_user_and_date_range(
        self,
        user_id: int,
        from_date: date,
        to_date: date,
        limit: int,
        offset: int,
    ) -> tuple[list[ChatMessageDetail], int]:
        messages, total = await self._chat_repo.get_by_user_id_and_date_range(
            user_id=user_id,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            offset=offset,
        )
        return [
            ChatMessageDetail.model_validate(m) for m in messages
        ], total

    async def get_user_chat_history(
        self,
        user_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ChatMessageDetail], int]:
        messages, total = await self._chat_repo.get_user_chat_history(
            user_id=user_id,
            limit=limit,
            offset=offset,
        )
        return [
            ChatMessageDetail.model_validate(m) for m in messages
        ], total

    async def _get_persona_settings(self, user_id: str, db: AsyncSession | None) -> PersonaSettings:
        if not db or not user_id or not str(user_id).isdigit():
            return PersonaSettings()
        try:
            import inspect
            from sqlalchemy import select
            from app.db.tables import OwnerPersona
            raw_res = db.execute(select(OwnerPersona).where(OwnerPersona.owner_id == int(user_id)))
            res = await raw_res if inspect.isawaitable(raw_res) else raw_res
            row = res.scalar_one_or_none()
            if row and isinstance(row, OwnerPersona):
                lang = row.primary_language if isinstance(row.primary_language, PersonaLanguage) else PersonaLanguage(row.primary_language)
                return PersonaSettings(
                    enabled=bool(row.persona_enabled),
                    roast_level=int(row.roast_level),
                    opt_in_roast_2_3=bool(row.opt_in_roast_2_3),
                    primary_language=lang,
                    banter_while_working=bool(row.banter_while_working),
                    owner_nickname=str(row.owner_nickname),
                )
            return PersonaSettings()
        except Exception as e:
            logger.error("Failed to query owner persona settings from database: %s", type(e).__name__)
            raise

