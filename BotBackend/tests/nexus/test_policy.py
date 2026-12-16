import pytest

from app.nexus.application.policy import (
    NexusPolicyError,
    NexusPolicyService,
)
from app.nexus.application.registry import (
    build_default_registry,
)
from app.nexus.domain.actions import NexusAction
from app.nexus.domain.enums import NexusRisk


@pytest.fixture
def policy():

    return NexusPolicyService(
        build_default_registry()
    )


def test_policy_overrides_llm_security_fields(
    policy,
):

    action = NexusAction(
        action="file.delete",
        parameters={
            "path": r"C:\test.txt"
        },
        risk=NexusRisk.SAFE,
        requires_confirmation=False,
    )

    validated = policy.validate(
        action
    )

    assert validated.risk == (
        NexusRisk.DANGEROUS
    )

    assert (
        validated.requires_confirmation
        is True
    )


def test_open_app_requires_app(
    policy,
):

    action = NexusAction(
        action="app.open",
        parameters={},
    )

    with pytest.raises(
        NexusPolicyError
    ):
        policy.validate(action)


def test_mouse_click_coordinates(
    policy,
):

    action = NexusAction(
        action="input.mouse_click",
        parameters={
            "x": 100,
            "y": 200,
        },
    )

    validated = policy.validate(
        action
    )

    assert validated.action == (
        "input.mouse_click"
    )


def test_invalid_browser_scheme(
    policy,
):

    action = NexusAction(
        action="browser.open_url",
        parameters={
            "url": "file:///C:/test.txt"
        },
    )

    with pytest.raises(
        NexusPolicyError
    ):
        policy.validate(action)