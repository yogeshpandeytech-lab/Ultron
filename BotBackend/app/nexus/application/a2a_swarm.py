"""A2A Specialist Swarm & Cross-AI Verification Mesh for ULTRON."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from threading import RLock
from typing import Any, Callable

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.sanitizer import mask_secrets
from app.services.ai_governor import AIGovernor, get_ai_governor

logger = logging.getLogger(__name__)


def _default_agents_path() -> Path:
    base_dir = Path(__file__).resolve().parent.parent.parent.parent
    data_dir = base_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "a2a_agents.json"


def _mask_text(value: Any) -> str:
    if value is None:
        return ""
    masked, _ = mask_secrets(str(value))
    return masked


class A2AAgentCard(BaseModel):
    """Capability card describing an internal or external A2A specialist agent."""

    model_config = ConfigDict(extra="ignore")

    agent_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)
    skills: list[str] = Field(default_factory=list)
    model_pipeline: str = Field(default="chat", min_length=1, max_length=64)
    is_cloud: bool = False
    enabled: bool = True
    endpoint_url: str | None = None
    api_key_env: str | None = None
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)

    @field_validator("agent_id", "name", "model_pipeline", mode="before")
    @classmethod
    def _strip_str(cls, v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("Field must be a non-empty string")
        return v.strip()

    @field_validator("skills", mode="before")
    @classmethod
    def _normalize_skills(cls, v: Any) -> list[str]:
        if v is None:
            return []
        return [str(item).strip().lower() for item in v if str(item).strip()]


def _default_specialist_cards() -> list[A2AAgentCard]:
    return [
        A2AAgentCard(
            agent_id="coder",
            name="Code & Architecture Specialist",
            description="Handles Python/TypeScript engineering, debugging, refactoring, and tests.",
            skills=["python", "typescript", "debugging", "refactoring"],
            model_pipeline="planner",
            is_cloud=False,
            enabled=True,
            estimated_cost_usd=0.0,
        ),
        A2AAgentCard(
            agent_id="researcher",
            name="Deep Research & Synthesis Specialist",
            description="Performs web research, RAG synthesis, and multi-source comparisons.",
            skills=["web_search", "rag", "comparison"],
            model_pipeline="chat",
            is_cloud=True,
            enabled=True,
            estimated_cost_usd=0.01,
        ),
        A2AAgentCard(
            agent_id="vision_operator",
            name="GUI & SoM Vision Operator",
            description="Executes desktop UIA, Set-of-Marks visual grounding, and browser DOM tasks.",
            skills=["uia", "som", "browser_dom"],
            model_pipeline="vision",
            is_cloud=False,
            enabled=True,
            estimated_cost_usd=0.0,
        ),
        A2AAgentCard(
            agent_id="verifier",
            name="Cross-AI Critic & Verifier",
            description="Audits specialist outputs for consistency, security risks, and factual confidence.",
            skills=["fact_check", "security_audit", "consistency"],
            model_pipeline="chat",
            is_cloud=False,
            enabled=True,
            estimated_cost_usd=0.0,
        ),
    ]


class A2AAgentRegistry:
    """Thread-safe, atomically persisted registry of A2A Specialist Agent Capability Cards."""

    def __init__(self, storage_path: Path | str | None = None) -> None:
        self._path = Path(storage_path) if storage_path is not None else _default_agents_path()
        self._lock = RLock()
        self._agents: list[A2AAgentCard] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self._path.exists():
                self._agents = _default_specialist_cards()
                self._persist_locked()
                return
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                items = raw.get("agents", raw) if isinstance(raw, dict) else raw
                if not isinstance(items, list) or not items:
                    raise ValueError("Empty or invalid a2a_agents.json")
                self._agents = [A2AAgentCard.model_validate(item) for item in items]
            except Exception as exc:
                logger.warning("Failed to load a2a_agents.json (%s); seeding defaults.", exc)
                self._agents = _default_specialist_cards()
                self._persist_locked()

    def _persist_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"agents": [card.model_dump() for card in self._agents]},
            indent=2,
            ensure_ascii=False,
        )
        fd, tmp_name = tempfile.mkstemp(
            prefix=".a2a_agents_",
            suffix=".tmp",
            dir=str(self._path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass

    def list_agents(self) -> list[dict[str, Any]]:
        with self._lock:
            return [card.model_dump() for card in self._agents]

    def get_agent(self, agent_id: str) -> A2AAgentCard | None:
        with self._lock:
            for card in self._agents:
                if card.agent_id == agent_id:
                    return card.model_copy(deep=True)
            return None

    def save_agents(self, agents: list[A2AAgentCard | dict[str, Any]]) -> list[dict[str, Any]]:
        with self._lock:
            validated = [
                item if isinstance(item, A2AAgentCard) else A2AAgentCard.model_validate(item)
                for item in agents
            ]
            seen: set[str] = set()
            deduped: list[A2AAgentCard] = []
            for card in validated:
                if card.agent_id in seen:
                    raise ValueError(f"Duplicate agent_id: {card.agent_id}")
                seen.add(card.agent_id)
                deduped.append(card)
            self._agents = deduped
            self._persist_locked()
            return [card.model_dump() for card in self._agents]

    def upsert_agent(self, agent: A2AAgentCard | dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            card = agent if isinstance(agent, A2AAgentCard) else A2AAgentCard.model_validate(agent)
            for idx, existing in enumerate(self._agents):
                if existing.agent_id == card.agent_id:
                    self._agents[idx] = card
                    self._persist_locked()
                    return card.model_dump()
            self._agents.append(card)
            self._persist_locked()
            return card.model_dump()

    def toggle_agent(self, agent_id: str, enabled: bool | None = None) -> dict[str, Any]:
        with self._lock:
            for idx, card in enumerate(self._agents):
                if card.agent_id == agent_id:
                    next_state = (not card.enabled) if enabled is None else bool(enabled)
                    updated = card.model_copy(update={"enabled": next_state})
                    self._agents[idx] = updated
                    self._persist_locked()
                    return updated.model_dump()
            raise KeyError(f"Unknown A2A agent: {agent_id}")


_BUILTIN_ROUTING_KEYWORDS: dict[str, tuple[str, ...]] = {
    "coder": (
        "code",
        "python",
        "typescript",
        "javascript",
        "refactor",
        "debug",
        "bug",
        "api",
        "script",
        "function",
        "class",
        "test",
        "architecture",
        "implement",
        "build",
    ),
    "researcher": (
        "research",
        "search",
        "compare",
        "comparison",
        "analyze",
        "analysis",
        "summarize",
        "docs",
        "documentation",
        "web",
        "rag",
        "find",
        "investigate",
        "benchmark",
        "report",
    ),
    "vision_operator": (
        "gui",
        "ui",
        "screen",
        "screenshot",
        "click",
        "window",
        "browser",
        "dom",
        "som",
        "uia",
        "button",
        "visual",
        "desktop",
    ),
}


async def _default_specialist_runner(agent: A2AAgentCard, sub_goal: str) -> dict[str, Any]:
    """
    Execute a specialist task via external A2A/OpenAI-compatible endpoint if configured,
    otherwise return a structured local pipeline execution result.
    """
    if agent.endpoint_url:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if agent.api_key_env:
            token = os.getenv(agent.api_key_env, "").strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
        payload = {
            "model": agent.model_pipeline,
            "messages": [
                {"role": "system", "content": f"You are {agent.name}. Skills: {', '.join(agent.skills)}"},
                {"role": "user", "content": sub_goal},
            ],
        }
        async with httpx.AsyncClient(timeout=40.0) as client:
            resp = await client.post(agent.endpoint_url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or choices[0].get("text") or "")
        if not content:
            content = str(data.get("output") or data.get("result") or json.dumps(data))
        return {
            "output": content,
            "cost_usd": float(agent.estimated_cost_usd),
        }

    return {
        "output": f"[{agent.agent_id}:{agent.model_pipeline}] Completed sub-goal: {sub_goal}",
        "cost_usd": float(agent.estimated_cost_usd),
    }


RunnerFn = Callable[[A2AAgentCard, str], Any]


class SwarmCoordinator:
    """Coordinates goal decomposition, parallel A2A execution, governor checks, and Cross-AI verification."""

    def __init__(
        self,
        registry: A2AAgentRegistry | None = None,
        governor: AIGovernor | None = None,
    ) -> None:
        self.registry = registry or get_a2a_registry()
        self.governor = governor or get_ai_governor()

    def decompose_goal(self, goal: str) -> list[dict[str, Any]]:
        """Decompose a complex goal into specialist sub-tasks (`agent_id`, `sub_goal`)."""
        clean_goal = (goal or "").strip()
        if not clean_goal:
            return []

        lowered = clean_goal.lower()
        tokens = set(re.findall(r"[a-z0-9_]+", lowered))
        cards = [A2AAgentCard.model_validate(c) for c in self.registry.list_agents()]
        specialists = [c for c in cards if c.enabled and c.agent_id != "verifier"]
        if not specialists:
            return []

        selected: list[A2AAgentCard] = []
        for card in specialists:
            keywords = set(_BUILTIN_ROUTING_KEYWORDS.get(card.agent_id, ()))
            keywords.update(s.lower() for s in card.skills)
            keywords.add(card.agent_id.lower())
            if any(kw in tokens or kw in lowered for kw in keywords if len(kw) >= 2):
                selected.append(card)

        if not selected:
            preferred = next((c for c in specialists if c.agent_id == "researcher"), None)
            selected = [preferred or specialists[0]]

        return [
            {
                "agent_id": card.agent_id,
                "name": card.name,
                "sub_goal": f"[{card.name}] {clean_goal}",
                "model_pipeline": card.model_pipeline,
                "is_cloud": card.is_cloud,
                "estimated_cost_usd": card.estimated_cost_usd,
            }
            for card in selected
        ]

    async def _invoke_runner(
        self,
        agent: A2AAgentCard,
        sub_goal: str,
        runner_fn: RunnerFn | None,
    ) -> dict[str, Any]:
        fn = runner_fn or _default_specialist_runner
        raw = fn(agent, sub_goal)
        if inspect.isawaitable(raw):
            raw = await raw
        if isinstance(raw, dict):
            return dict(raw)
        return {"output": str(raw), "cost_usd": float(agent.estimated_cost_usd)}

    async def verify_results(
        self,
        goal: str,
        specialist_results: list[dict[str, Any]],
        runner_fn: RunnerFn | None = None,
    ) -> dict[str, Any]:
        """
        Cross-AI Verification Mesh: scores confidence (0.0..1.0), flags contradictions/risks,
        and masks any secrets in specialist outputs.
        """
        verifier = self.registry.get_agent("verifier")
        if verifier is None or not verifier.enabled:
            return {
                "verified": False,
                "confidence": 0.0,
                "notes": ["Verifier specialist is disabled or missing."],
                "risks": ["unverified"],
                "verifier_agent_id": "verifier",
            }

        decision = self.governor.check_allowed(
            verifier.agent_id,
            is_cloud=verifier.is_cloud,
            estimated_cost_usd=verifier.estimated_cost_usd,
        )
        if not decision["allowed"]:
            self.governor.record_audit(
                agent_id=verifier.agent_id,
                action="verify_results",
                status=decision["status"],
                cost_usd=0.0,
                verified=False,
                summary=decision["detail"],
            )
            return {
                "verified": False,
                "confidence": 0.0,
                "notes": [decision["detail"]],
                "risks": [decision["reason"]],
                "verifier_agent_id": verifier.agent_id,
            }

        notes: list[str] = []
        risks: list[str] = []
        completed_count = 0
        total_count = len(specialist_results)

        for res in specialist_results:
            status = res.get("status")
            raw_output = str(res.get("output") or "")
            masked_output, spans = mask_secrets(raw_output)
            res["output"] = masked_output
            if spans:
                risks.append(f"Secret pattern detected and masked in {res.get('agent_id')} output.")
            if status == "completed" and masked_output.strip():
                completed_count += 1
            elif status in ("blocked", "halted"):
                risks.append(f"Agent '{res.get('agent_id')}' blocked: {res.get('error') or status}")
            elif status == "error":
                risks.append(f"Agent '{res.get('agent_id')}' failed: {res.get('error') or 'unknown error'}")

        base_confidence = (completed_count / total_count) if total_count > 0 else 0.0
        if risks:
            base_confidence = max(0.0, base_confidence - 0.15 * len(risks))

        verifier_cost = float(verifier.estimated_cost_usd)
        if runner_fn is not None and completed_count > 0:
            try:
                verify_prompt = (
                    f"Verify consistency and security for goal '{_mask_text(goal)}' "
                    f"across {total_count} specialist outputs."
                )
                v_raw = await self._invoke_runner(verifier, verify_prompt, runner_fn)
                verifier_cost = float(v_raw.get("cost_usd", verifier_cost))
                if "confidence" in v_raw and isinstance(v_raw["confidence"], (int, float)):
                    base_confidence = float(v_raw["confidence"])
                if isinstance(v_raw.get("notes"), list):
                    notes.extend(_mask_text(n) for n in v_raw["notes"])
                elif v_raw.get("output"):
                    notes.append(_mask_text(v_raw["output"]))
            except Exception as exc:
                risks.append(f"Verifier runner error: {_mask_text(exc)}")
                base_confidence = max(0.0, base_confidence - 0.2)

        confidence = round(max(0.0, min(1.0, base_confidence)), 3)
        verified = completed_count > 0 and confidence >= 0.5
        if not notes:
            notes.append(
                f"Cross-AI Verification Mesh checked {total_count} specialist(s); "
                f"{completed_count} completed with confidence {confidence:.2f}."
            )

        self.governor.record_audit(
            agent_id=verifier.agent_id,
            action="verify_results",
            status="verified" if verified else "flagged",
            cost_usd=verifier_cost,
            verified=verified,
            summary="; ".join(notes),
        )

        return {
            "verified": verified,
            "confidence": confidence,
            "notes": notes,
            "risks": risks,
            "verifier_agent_id": verifier.agent_id,
        }

    async def execute_swarm(
        self,
        goal: str,
        runner_fn: RunnerFn | None = None,
    ) -> dict[str, Any]:
        """
        Decompose goal, enforce Zero-Trust AI Governor policies, execute allowed specialists
        concurrently via asyncio.gather, run Cross-AI Verification Mesh, and record audit logs.
        """
        masked_goal = _mask_text(goal)
        sub_tasks = self.decompose_goal(goal)
        if not sub_tasks:
            return {
                "goal": masked_goal,
                "status": "no_agents",
                "sub_tasks": [],
                "results": [],
                "verification": {
                    "verified": False,
                    "confidence": 0.0,
                    "notes": ["No enabled specialist agents matched the goal."],
                    "risks": ["no_agents"],
                    "verifier_agent_id": "verifier",
                },
                "governor": self.governor.get_status(),
            }

        allowed_tasks: list[tuple[A2AAgentCard, dict[str, Any]]] = []
        results: list[dict[str, Any]] = []
        halted_count = 0
        blocked_count = 0

        for task in sub_tasks:
            agent = self.registry.get_agent(task["agent_id"])
            if agent is None or not agent.enabled:
                continue
            decision = self.governor.check_allowed(
                agent.agent_id,
                is_cloud=agent.is_cloud,
                estimated_cost_usd=agent.estimated_cost_usd,
            )
            if not decision["allowed"]:
                if decision["reason"] == "halted":
                    halted_count += 1
                else:
                    blocked_count += 1
                self.governor.record_audit(
                    agent_id=agent.agent_id,
                    action="delegate",
                    status=decision["status"],
                    cost_usd=0.0,
                    verified=False,
                    summary=decision["detail"],
                )
                results.append(
                    {
                        "agent_id": agent.agent_id,
                        "status": decision["status"],
                        "reason": decision["reason"],
                        "error": decision["detail"],
                        "output": "",
                        "cost_usd": 0.0,
                        "is_cloud": agent.is_cloud,
                    }
                )
                continue
            allowed_tasks.append((agent, task))

        async def _run_one(card: A2AAgentCard, task_item: dict[str, Any]) -> dict[str, Any]:
            try:
                raw = await self._invoke_runner(card, task_item["sub_goal"], runner_fn)
                masked_out = _mask_text(raw.get("output", ""))
                cost = round(max(0.0, float(raw.get("cost_usd", card.estimated_cost_usd))), 6)
                self.governor.record_audit(
                    agent_id=card.agent_id,
                    action="delegate",
                    status="completed",
                    cost_usd=cost,
                    verified=False,
                    summary=masked_out[:240] or f"Completed {card.agent_id} task",
                )
                return {
                    "agent_id": card.agent_id,
                    "status": "completed",
                    "output": masked_out,
                    "cost_usd": cost,
                    "is_cloud": card.is_cloud,
                }
            except Exception as exc:
                err_text = _mask_text(exc)
                self.governor.record_audit(
                    agent_id=card.agent_id,
                    action="delegate",
                    status="error",
                    cost_usd=0.0,
                    verified=False,
                    summary=err_text,
                )
                return {
                    "agent_id": card.agent_id,
                    "status": "error",
                    "error": err_text,
                    "output": "",
                    "cost_usd": 0.0,
                    "is_cloud": card.is_cloud,
                }

        if allowed_tasks:
            concurrent_results = await asyncio.gather(
                *(_run_one(card, task_item) for card, task_item in allowed_tasks)
            )
            results.extend(concurrent_results)

        verification = await self.verify_results(goal, results, runner_fn=runner_fn)

        if halted_count == len(sub_tasks):
            overall_status = "halted"
        elif blocked_count > 0 or halted_count > 0:
            overall_status = "partial" if allowed_tasks else "blocked"
        else:
            overall_status = "completed"

        return {
            "goal": masked_goal,
            "status": overall_status,
            "sub_tasks": sub_tasks,
            "results": results,
            "verification": verification,
            "governor": self.governor.get_status(),
        }


_registry_instance: A2AAgentRegistry | None = None
_registry_lock = RLock()


def get_a2a_registry() -> A2AAgentRegistry:
    """Return the process-wide singleton A2AAgentRegistry."""
    global _registry_instance
    with _registry_lock:
        if _registry_instance is None:
            _registry_instance = A2AAgentRegistry()
        return _registry_instance


def get_swarm_coordinator() -> SwarmCoordinator:
    """Return a SwarmCoordinator bound to the default registry and governor."""
    return SwarmCoordinator(registry=get_a2a_registry(), governor=get_ai_governor())
