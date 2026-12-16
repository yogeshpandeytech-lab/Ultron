from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from app.nexus.domain.workflow_memory import (
    KnowledgeEvaluationResult,
    ParameterDefinition,
    WorkflowProcedure,
)

logger = logging.getLogger(__name__)


class WorkflowMemoryStore:
    """
    Local persistent storage and knowledge evaluator for learned owner workflows.
    Ensures that when the owner teaches or executes tasks, every step sequence and
    required knowledge schema is remembered permanently across restarts.
    """

    def __init__(self, storage_path: str | Path | None = None) -> None:
        if storage_path is None:
            # Default to backend data directory
            base_dir = Path(__file__).resolve().parent.parent.parent.parent
            data_dir = base_dir / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            self.storage_path = data_dir / "nexus_workflows.json"
        else:
            self.storage_path = Path(storage_path)
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)

        self._cache: dict[str, WorkflowProcedure] = {}
        self._load()

    def _load(self) -> None:
        if not self.storage_path.exists():
            # Seed with common foundational Jarvis procedures
            self._seed_default_workflows()
            self._save()
            return

        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                for item in data.values():
                    workflow = WorkflowProcedure.model_validate(item)
                    self._cache[workflow.id] = workflow
        except Exception as exc:
            logger.error("Failed to load workflow memory from %s: %s", self.storage_path, exc)
            self._seed_default_workflows()

    def _save(self) -> None:
        try:
            with open(self.storage_path, "w", encoding="utf-8") as f:
                dump = {k: v.model_dump(mode="json") for k, v in self._cache.items()}
                json.dump(dump, f, indent=2, ensure_ascii=False)
        except Exception as exc:
            logger.error("Failed to persist workflow memory to %s: %s", self.storage_path, exc)

    def _seed_default_workflows(self) -> None:
        """Seeds foundational default workflows for web research, diagnostics, and workspace info."""
        now = time.time()
        # 1. Multi-modal Web Research
        web_research = WorkflowProcedure(
            id="workflow-web-research",
            owner_id="system",
            intent_trigger="search web",
            description="Perform multi-modal web search, extract text, images, and videos, and synthesize an intelligence summary.",
            keywords=["search", "web", "internet", "lookup", "google", "find", "information"],
            required_parameters=[
                ParameterDefinition(
                    name="query",
                    description="The subject or question to research on the web",
                    type="string",
                    required=True,
                    sample_value="latest James Webb discoveries",
                ),
                ParameterDefinition(
                    name="media_type",
                    description="Types of media to harvest (all, text, image, video)",
                    type="string",
                    required=False,
                    default="all",
                ),
            ],
            segments_template=[
                {
                    "title": "Live Multi-Source Web Search & Briefing",
                    "description": "Fetch live web/news results across multiple sources and synthesize a cited briefing",
                    "action": "web.search",
                    "parameter_mapping": {"query": "{query}", "media_type": "{media_type}"},
                },
            ],
            learned_at=now,
        )
        self._cache[web_research.id] = web_research

        # 2. System Diagnostic Scan
        sys_diag = WorkflowProcedure(
            id="workflow-system-diagnostics",
            owner_id="system",
            intent_trigger="system diagnostics",
            description="Perform full hardware and OS diagnostic analysis with visual screen observation.",
            keywords=["diagnostic", "diagnostics", "hardware", "cpu", "memory", "health", "system check"],
            required_parameters=[],
            segments_template=[
                {
                    "title": "Capture Hardware Telemetry",
                    "description": "Collect CPU, memory, and uptime metrics",
                    "action": "system.info",
                    "parameter_mapping": {},
                },
                {
                    "title": "Observe Visual State",
                    "description": "Capture system screen observation",
                    "action": "system.screenshot",
                    "parameter_mapping": {},
                },
            ],
            learned_at=now,
        )
        self._cache[sys_diag.id] = sys_diag

    def save_workflow(self, workflow: WorkflowProcedure) -> None:
        self._cache[workflow.id] = workflow
        self._save()

    def get_workflow(self, workflow_id: str) -> WorkflowProcedure | None:
        return self._cache.get(workflow_id)

    def list_workflows(self, owner_id: str | None = None) -> list[WorkflowProcedure]:
        if owner_id is None:
            return list(self._cache.values())
        return [w for w in self._cache.values() if w.owner_id in {owner_id, "system"}]

    def find_matching_workflow(self, owner_id: str, query: str) -> WorkflowProcedure | None:
        """
        Finds a matching learned workflow procedure using strict intent matching.
        Avoids false-positive keyword overlap that hijacks fresh desktop actions.
        """
        stopwords = {"the", "a", "an", "please", "for", "about", "on", "in", "to", "and", "of"}
        clean = query.lower().strip()
        query_words = set(re.findall(r"\w+", clean)) - stopwords

        for workflow in self.list_workflows(owner_id):
            trigger_clean = workflow.intent_trigger.lower().strip()
            trigger_words = set(re.findall(r"\w+", trigger_clean)) - stopwords

            # Exact match on intent trigger phrase
            if trigger_clean == clean:
                return workflow

            # Direct intent trigger prefix match
            if clean.startswith(trigger_clean + " "):
                return workflow

            # Trigger phrase is contained in query
            if trigger_clean in clean:
                return workflow

            # All trigger words exist in the query
            if trigger_words and trigger_words.issubset(query_words):
                return workflow

        return None

    def evaluate_knowledge(
        self,
        workflow: WorkflowProcedure,
        user_query: str,
        provided_params: dict[str, Any] | None = None,
    ) -> KnowledgeEvaluationResult:
        """
        Calculates how much knowledge NEXUS has for this specific task.
        Extracts known parameters and identifies missing required knowledge.
        """
        provided = dict(provided_params or {})
        known_params: dict[str, Any] = {}
        missing_params: list[ParameterDefinition] = []
        questions: list[str] = []

        query_lower = user_query.lower()

        # Heuristic parameter extraction from user query
        for param in workflow.required_parameters:
            name = param.name
            val = provided.get(name)

            if val is None:
                # Try to extract search query
                if name == "query":
                    # Strip trigger prefixes like "search web for", "search about", etc.
                    extracted = re.sub(
                        r"^(please\s+)?(search|look\s*up|find|google)\s+(the\s+)?(web|internet)\s+(for|about)\s+",
                        "",
                        user_query,
                        flags=re.IGNORECASE,
                    ).strip()
                    if extracted and extracted != user_query:
                        val = extracted
                    elif len(user_query.split()) > 2:
                        val = user_query

                elif name == "url":
                    url_match = re.search(r"https?://[^\s]+", user_query)
                    if url_match:
                        val = url_match.group(0)

            if val is not None and str(val).strip():
                known_params[name] = val
            elif param.default is not None:
                known_params[name] = param.default
            elif param.required:
                missing_params.append(param)
                questions.append(
                    f"Please provide the {param.name} ({param.description})"
                )

        total_required = len([p for p in workflow.required_parameters if p.required])
        if total_required == 0:
            percentage = 100
        else:
            fulfilled = total_required - len(missing_params)
            percentage = max(0, min(100, int((fulfilled / total_required) * 100)))

        is_ready = len(missing_params) == 0

        if is_ready:
            message = f"Knowledge complete ({percentage}%). Ready to execute workflow '{workflow.intent_trigger}'."
        else:
            missing_names = ", ".join(p.name for p in missing_params)
            message = (
                f"Knowledge incomplete ({percentage}%). NEXUS needs additional details: {missing_names}."
            )

        return KnowledgeEvaluationResult(
            workflow_id=workflow.id,
            workflow_name=workflow.intent_trigger,
            is_ready=is_ready,
            completeness_percentage=percentage,
            known_parameters=known_params,
            missing_parameters=missing_params,
            clarification_questions=questions,
            message=message,
        )

    def record_procedure(
        self,
        *,
        owner_id: str,
        intent_trigger: str,
        description: str,
        keywords: list[str] | None = None,
        required_parameters: list[ParameterDefinition] | None = None,
        segments_template: list[dict[str, Any]],
    ) -> WorkflowProcedure:
        """
        Permanently learns a new procedure taught or triggered by the owner.
        """
        now = time.time()
        existing = self.find_matching_workflow(owner_id, intent_trigger)
        if existing and existing.owner_id == owner_id:
            existing.execution_count += 1
            existing.last_executed_at = now
            existing.segments_template = segments_template
            if required_parameters:
                existing.required_parameters = required_parameters
            self._save()
            return existing

        auto_keywords = list(keywords or [])
        if not auto_keywords:
            auto_keywords = list(set(re.findall(r"\w+", intent_trigger.lower())))

        procedure = WorkflowProcedure(
            owner_id=owner_id,
            intent_trigger=intent_trigger,
            description=description,
            keywords=auto_keywords,
            required_parameters=required_parameters or [],
            segments_template=segments_template,
            execution_count=1,
            learned_at=now,
            last_executed_at=now,
        )
        self.save_workflow(procedure)
        logger.info("Recorded new permanent workflow procedure '%s' for owner %s", intent_trigger, owner_id)
        return procedure

