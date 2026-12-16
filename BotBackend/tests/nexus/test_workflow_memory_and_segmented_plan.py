from unittest.mock import AsyncMock, MagicMock
import pytest
import time

from app.nexus.application.orchestrator import NexusOrchestrator
from app.nexus.application.policy import NexusPolicyService
from app.nexus.application.registry import build_default_registry
from app.nexus.domain.workflow_memory import ParameterDefinition, WorkflowProcedure
from app.nexus.infrastructure.workflow_memory_store import WorkflowMemoryStore


@pytest.fixture
def temp_memory_store(tmp_path):
    storage_file = tmp_path / "test_workflows.json"
    return WorkflowMemoryStore(storage_path=storage_file)


def test_workflow_memory_seed_and_matching(temp_memory_store):
    # Check default seeded web research workflow
    matched = temp_memory_store.find_matching_workflow("user-1", "search the web for James Webb telescope")
    assert matched is not None
    assert matched.id == "workflow-web-research"


def test_knowledge_evaluation_identifies_missing_vs_known(temp_memory_store):
    matched = temp_memory_store.find_matching_workflow("user-1", "search web")
    assert matched is not None

    # Missing query
    eval_incomplete = temp_memory_store.evaluate_knowledge(matched, "search web", {})
    assert eval_incomplete.is_ready is False
    assert len(eval_incomplete.missing_parameters) == 1
    assert eval_incomplete.missing_parameters[0].name == "query"
    assert len(eval_incomplete.clarification_questions) == 1

    # Provided query
    eval_ready = temp_memory_store.evaluate_knowledge(matched, "search web for Mars rover", {"query": "Mars rover"})
    assert eval_ready.is_ready is True
    assert eval_ready.known_parameters["query"] == "Mars rover"
    assert eval_ready.completeness_percentage == 100


def test_record_new_procedure_and_permanent_persistence(temp_memory_store, tmp_path):
    new_proc = temp_memory_store.record_procedure(
        owner_id="owner-42",
        intent_trigger="daily morning briefing",
        description="Searches weather and top tech news and compiles briefing",
        keywords=["morning", "briefing", "daily"],
        required_parameters=[
            ParameterDefinition(name="city", description="Target city for weather", type="string", required=True)
        ],
        segments_template=[
            {
                "title": "Fetch Weather",
                "action": "web.search",
                "parameter_mapping": {"query": "weather in {city}"},
            }
        ],
    )
    assert new_proc.intent_trigger == "daily morning briefing"

    # Reload fresh store from same storage file
    reloaded_store = WorkflowMemoryStore(storage_path=tmp_path / "test_workflows.json")
    found = reloaded_store.find_matching_workflow("owner-42", "run daily morning briefing")
    assert found is not None
    assert found.intent_trigger == "daily morning briefing"
    assert len(found.required_parameters) == 1


@pytest.mark.asyncio
async def test_orchestrator_segmented_web_search_execution(temp_memory_store):
    registry = build_default_registry()
    policy = NexusPolicyService(registry)
    mock_planner = MagicMock()
    mock_planner.plan = AsyncMock(return_value=None)
    mock_repo = MagicMock()
    mock_transport = MagicMock()

    mock_search = MagicMock()
    mock_search.search = AsyncMock(
        return_value={
            "query": "SpaceX Starship",
            "summary": "Starship is a reusable spacecraft.",
            "results": [{"title": "Starship Updates", "snippet": "Recent test flight.", "url": "https://spacex.com"}],
            "media": {
                "images": [{"url": "https://img.com/starship.jpg", "title": "Starship launch"}],
                "videos": [{"url": "https://youtube.com/watch?v=123", "title": "Starship Flight"}],
                "audios": [],
                "links": [{"title": "SpaceX", "url": "https://spacex.com"}],
            },
        }
    )

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=policy,
        repository=mock_repo,
        transport=mock_transport,
        workflow_memory=temp_memory_store,
        web_search_provider=mock_search,
    )

    result = await orchestrator.plan_and_execute_task(
        user_id="owner-1",
        query="search the web for SpaceX Starship",
        provided_params={"query": "SpaceX Starship"},
    )

    assert result["type"] == "nexus.task.completed"
    assert "Starship is a reusable spacecraft." in result["summary"]
    assert len(result["media"]["images"]) == 1
    assert len(result["media"]["videos"]) == 1
    assert result["media"]["images"][0]["title"] == "Starship launch"


@pytest.mark.asyncio
async def test_orchestrator_prompts_clarification_when_knowledge_missing(temp_memory_store):
    registry = build_default_registry()
    policy = NexusPolicyService(registry)
    mock_planner = MagicMock()
    mock_planner.plan = AsyncMock(return_value=None)
    mock_repo = MagicMock()
    mock_transport = MagicMock()

    orchestrator = NexusOrchestrator(
        planner=mock_planner,
        policy=policy,
        repository=mock_repo,
        transport=mock_transport,
        workflow_memory=temp_memory_store,
    )

    # Empty search with no query parameter will trigger clarification
    result = await orchestrator.plan_and_execute_task(
        user_id="owner-1",
        query="search web",
        provided_params={},
    )

    assert result["type"] == "nexus.task.clarification"
    assert len(result["questions"]) > 0
    assert result["evaluation"]["is_ready"] is False

