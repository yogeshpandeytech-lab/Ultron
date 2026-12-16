import pytest
from app.nexus.application.registry import (
    NexusCommandRegistry,
    NexusPluginRegistry,
    build_default_registry,
)
from app.nexus.domain.enums import NexusRisk


def test_registry_registration_and_retrieval():
    reg = NexusCommandRegistry()
    reg.register(
        "custom.echo",
        description="Echo input text",
        risk=NexusRisk.SAFE,
        parameters_schema={
            "type": "object",
            "properties": {"msg": {"type": "string"}},
            "required": ["msg"],
        },
    )

    assert reg.exists("custom.echo")
    tool = reg.get("custom.echo")
    assert tool["name"] == "custom.echo"
    assert tool["risk"] == "safe"
    assert tool["parameters_schema"]["required"] == ["msg"]

    with pytest.raises(ValueError, match="already registered"):
        reg.register("custom.echo", description="dup", risk=NexusRisk.SAFE)


def test_registry_tool_decorator():
    reg = NexusPluginRegistry()

    @reg.register_tool(
        "math.add",
        description="Add two numbers",
        parameters_schema={
            "type": "object",
            "properties": {
                "a": {"type": "number"},
                "b": {"type": "number"},
            },
            "required": ["a", "b"],
        },
    )
    def add(a: float, b: float) -> float:
        return a + b

    assert reg.exists("math.add")
    handler = reg.get_handler("math.add")
    assert handler is not None
    assert handler(3, 4) == 7


def test_registry_export_to_tool_definitions():
    reg = build_default_registry()
    defs = reg.to_tool_definitions()
    assert len(defs) >= 15

    names = {d["function"]["name"] for d in defs}
    assert "web.search" in names
    assert "web.fetch" in names
    assert "web.search_agent" in names
    assert "clipboard.get" in names
    assert "system.shell_exec" in names
    assert "file.delete" in names

    search_tool = next(d for d in defs if d["function"]["name"] == "web.search")
    assert search_tool["type"] == "function"
    assert "query" in search_tool["function"]["parameters"]["properties"]


def test_registry_parameter_validation():
    reg = build_default_registry()

    # Valid parameters
    valid = reg.validate_parameters("web.search", {"query": "weather in Delhi"})
    assert valid["query"] == "weather in Delhi"

    # Missing required parameter 'query'
    with pytest.raises(ValueError, match="Missing required parameter 'query'"):
        reg.validate_parameters("web.search", {"limit": 10})


def test_registry_risk_tiers_derived_from_policy_single_source_of_truth():
    """
    Verifies that for every registered action, the registry risk tier, confirmation,
    and screenshot requirements are derived directly from policy.py as the single source of truth.
    file.*, system.shell_exec and app.close must be the highest risk tiers.
    """
    from app.nexus.application.policy import get_action_policy
    from app.nexus.domain.enums import NexusRisk

    reg = build_default_registry()
    commands = reg.all()

    for cmd in commands:
        name = cmd["name"]
        pol_risk, pol_confirm, pol_shot = get_action_policy(name)
        assert cmd["risk"] == pol_risk.value, f"Mismatch in risk tier for '{name}': {cmd['risk']} vs {pol_risk.value}"
        assert cmd["requires_confirmation"] == pol_confirm, f"Mismatch in confirmation for '{name}'"
        assert cmd["requires_screenshot"] == pol_shot, f"Mismatch in screenshot for '{name}'"

    # Verify highest risk invariants
    assert reg.get("file.delete")["risk"] == NexusRisk.DANGEROUS.value
    assert reg.get("file.delete")["requires_confirmation"] is True
    assert reg.get("file.create")["risk"] == NexusRisk.SENSITIVE.value
    assert reg.get("file.write")["risk"] == NexusRisk.SENSITIVE.value
    assert reg.get("system.shell_exec")["risk"] == NexusRisk.SENSITIVE.value
    assert reg.get("system.shell_exec")["requires_confirmation"] is True
    assert reg.get("app.close")["risk"] == NexusRisk.SENSITIVE.value
    assert reg.get("app.close")["requires_confirmation"] is True
