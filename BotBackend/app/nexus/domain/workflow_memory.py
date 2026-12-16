from __future__ import annotations

from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class ParameterDefinition(BaseModel):
    name: str
    description: str
    type: str = "string"
    required: bool = True
    default: Any | None = None
    sample_value: Any | None = None


class WorkflowProcedure(BaseModel):
    """
    Permanent learned workflow procedure taught or demonstrated by the owner.
    NEXUS stores these locally so in future runs it knows the exact step sequence,
    assesses how much knowledge it has, and asks only for what is missing.
    """
    id: str = Field(default_factory=lambda: str(uuid4()))
    owner_id: str
    intent_trigger: str  # Primary name / trigger command
    description: str
    keywords: list[str] = Field(default_factory=list)
    required_parameters: list[ParameterDefinition] = Field(default_factory=list)
    segments_template: list[dict[str, Any]] = Field(default_factory=list)
    execution_count: int = 0
    learned_at: float
    last_executed_at: float | None = None
    confidence_score: float = 1.0


class KnowledgeEvaluationResult(BaseModel):
    """
    Result of evaluating how much knowledge NEXUS has for a specific task.
    """
    workflow_id: str
    workflow_name: str
    is_ready: bool
    completeness_percentage: int
    known_parameters: dict[str, Any] = Field(default_factory=dict)
    missing_parameters: list[ParameterDefinition] = Field(default_factory=list)
    clarification_questions: list[str] = Field(default_factory=list)
    message: str

