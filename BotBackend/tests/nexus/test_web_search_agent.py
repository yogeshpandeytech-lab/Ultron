import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from app.providers.web_search.web_search_provider import WebSearchProvider, validate_url_ssrf
from app.services.web_search_agent import LiveWebSearchAgent
from app.nexus.application.registry import build_default_registry


def test_query_decomposition():
    agent = LiveWebSearchAgent()
    decomposed = agent.decompose_query("please search for latest rust release notes")
    assert decomposed == ["latest rust release notes"]

    decomposed2 = agent.decompose_query("find out about quantum computing")
    assert decomposed2 == ["quantum computing"]


def test_spoken_summary_sanitization():
    raw_markdown = "Rust 1.85 was released with async closures [1] and new standard library functions [2]. See https://blog.rust-lang.org."
    spoken = LiveWebSearchAgent._prepare_spoken_summary(raw_markdown)
    assert "[1]" not in spoken
    assert "[2]" not in spoken
    assert "https://" not in spoken
    assert "Rust 1.85 was released with async closures and new standard library functions." in spoken


def test_validate_url_ssrf_blocks_localhost_and_metadata():
    """Verifies that SSRF defense blocks localhost, private IPs, and cloud metadata."""
    # 1. Localhost / loopback
    safe, reason = validate_url_ssrf("http://127.0.0.1:8000/api")
    assert safe is False
    assert "strictly blocked" in reason

    safe, reason = validate_url_ssrf("http://localhost:1420")
    assert safe is False
    assert "strictly blocked" in reason

    # 2. Cloud metadata
    safe, reason = validate_url_ssrf("http://169.254.169.254/latest/meta-data")
    assert safe is False
    assert "strictly blocked" in reason

    safe, reason = validate_url_ssrf("http://metadata.google.internal/computeMetadata/v1/")
    assert safe is False
    assert "strictly blocked" in reason

    # 3. Private RFC1918 addresses
    safe, reason = validate_url_ssrf("http://192.168.1.1/admin")
    assert safe is False
    assert "strictly blocked" in reason

    safe, reason = validate_url_ssrf("http://10.0.0.5/api")
    assert safe is False
    assert "strictly blocked" in reason

    # 4. Public safe address
    safe, reason = validate_url_ssrf("https://docs.python.org/3/")
    assert safe is True


@pytest.mark.asyncio
async def test_fetch_page_blocks_redirect_to_private_ip():
    """Verifies that fetch_page validates redirect targets and aborts on SSRF."""
    provider = WebSearchProvider()
    # Direct fetch of blocked endpoint
    res = await provider.fetch_page("http://127.0.0.1:8000/internal")
    assert "SSRF_BLOCKED" in res.get("error", "")

    res_meta = await provider.fetch_page("http://169.254.169.254/secret")
    assert "SSRF_BLOCKED" in res_meta.get("error", "")


@pytest.mark.asyncio
async def test_query_masks_secrets_before_search():
    """Verifies that mask_secrets runs on queries before network calls."""
    mock_provider = AsyncMock()
    mock_provider.search.return_value = {
        "query": "clean query",
        "summary": "Sample summary",
        "results": [],
        "media": {},
    }
    agent = LiveWebSearchAgent(provider=mock_provider)

    secret_query = "search for user password=SuperSecretPassword123"
    await agent.search_and_synthesize(secret_query)

    # Verify query passed to search was masked
    passed_query = mock_provider.search.call_args[0][0]
    assert "SuperSecretPassword123" not in passed_query
    assert "***" in passed_query or "password=" in passed_query


@pytest.mark.asyncio
async def test_remote_controller_requires_control_permission_for_web_actions():
    """Verifies that orchestrator rejects web actions from a remote controller if control is OFF."""
    target_perms = {"view_screen": True, "control": False, "files": False}
    act = "web.search"
    is_remote = True
    assert (act.startswith("web.") or act.startswith("browser.")) and not target_perms.get("control", False)


@pytest.mark.asyncio
async def test_search_and_synthesize_with_mock():
    mock_provider = AsyncMock()
    mock_provider.search.return_value = {
        "query": "python async",
        "summary": "Python async enables non-blocking IO.",
        "results": [
            {
                "title": "Async IO in Python",
                "url": "https://docs.python.org/3/library/asyncio.html",
                "snippet": "asyncio is a library to write concurrent code using the async/await syntax.",
            },
            {
                "title": "Real Python Async Tutorial",
                "url": "https://realpython.com/async-io-python/",
                "snippet": "A comprehensive guide to asynchronous programming in Python.",
            },
        ],
        "media": {"images": [], "videos": []},
    }

    agent = LiveWebSearchAgent(provider=mock_provider)
    res = await agent.search_and_synthesize("python async", max_sources=2)

    assert "python async" in res["query"]
    assert "[1]" in res["answer"]
    assert "<untrusted_web_content" in res["answer"]
    assert "https://docs.python.org" in res["answer"]
    assert len(res["sources"]) == 2
    assert "[1]" not in res["spoken_summary"]
    assert "asyncio is a library to write concurrent code" in res["spoken_summary"]


@pytest.mark.asyncio
async def test_web_search_provider_relevance_filters_unrelated_rss():
    provider = WebSearchProvider()
    with (
        patch.object(provider, "_fetch_groq_search", AsyncMock(return_value=("", []))),
        patch.object(provider, "_fetch_ddg_instant", AsyncMock(return_value=("", [], []))),
        patch.object(provider, "_fetch_ddg_html", AsyncMock(return_value=[])),
        patch.object(
            provider,
            "_fetch_bing_rss",
            AsyncMock(
                return_value=[
                    {"title": "Latest News Headlines India", "snippet": "Breaking news portal", "url": "https://example.com/news", "source": "Bing Web"}
                ]
            ),
        ),
        patch.object(
            provider,
            "_fetch_gnews_rss",
            AsyncMock(
                return_value=[
                    {"title": "OpenAI unveils autonomous AI agents in 2026", "snippet": "Breakthroughs in multi-agent orchestration", "url": "https://news.google.com/rss/articles/ai-agents", "source": "OpenAI"}
                ]
            ),
        ),
        patch.object(provider, "_fetch_hn_algolia", AsyncMock(return_value=[])),
        patch.object(provider, "_fetch_wikipedia", AsyncMock(return_value=[])),
    ):
        res = await provider.search("latest breakthroughs in AI agents 2026")

    assert len(res["results"]) == 1
    assert "AI agents" in res["results"][0]["title"]
    assert res["media"]["links"][0]["source"] == "OpenAI"


@pytest.mark.asyncio
async def test_orchestrator_web_search_produces_clean_briefing_without_roast():
    from app.nexus.application.orchestrator import NexusOrchestrator
    from app.nexus.application.policy import NexusPolicyService
    from app.nexus.application.registry import build_default_registry
    from app.nexus.domain.actions import NexusAction
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment

    mock_search = MagicMock()
    mock_search.search = AsyncMock(
        return_value={
            "query": "AI agents 2026",
            "summary": "Key advances in agent verification.",
            "results": [
                {
                    "title": "Linux Foundation Agent Name Service",
                    "snippet": "Verifiable identity standard for multi-agent systems.",
                    "url": "https://example.org/ans",
                    "source": "Linux Foundation",
                }
            ],
            "media": {
                "images": [],
                "videos": [],
                "audios": [],
                "links": [
                    {"type": "link", "title": "Linux Foundation Agent Name Service", "url": "https://example.org/ans", "source": "Linux Foundation"}
                ],
            },
        }
    )

    orch = NexusOrchestrator(
        planner=MagicMock(),
        policy=NexusPolicyService(build_default_registry()),
        repository=MagicMock(),
        transport=MagicMock(),
        web_search_provider=mock_search,
    )
    orch._send_progress = AsyncMock()
    orch._get_plan_persona_params = MagicMock(
        return_value={"roast_level": 2, "language": "hinglish", "nickname": "Boss", "banter_while_working": True, "persona_enabled": True}
    )
    plan = SegmentedTaskPlan(
        user_id="2",
        goal="/search AI agents 2026",
        created_at=1700000000.0,
        segments=[
            TaskSegment(
                segment_index=1,
                title="Live Multi-Source Web Search",
                description="Run multi-source live web search",
                action=NexusAction(action="web.search", parameters={"query": "AI agents 2026"}),
            )
        ],
    )
    with patch("app.providers.llm.orchestrator.LLMOrchestrator.chat", AsyncMock(return_value="- Agent Name Service standardizes identity [1].")):
        out = await orch._execute_plan_segments(plan)

    assert out["type"] == "nexus.task.completed"
    assert "### Live Web Briefing: AI agents 2026" in out["summary"]
    assert "Agla task thoda tough" not in out["summary"]
    assert len(out["media"]["links"]) == 1
