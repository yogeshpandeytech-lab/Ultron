from app.nexus.application.registry import (
    build_default_registry,
)


def test_default_registry_contains_expected_actions():

    registry = build_default_registry()

    assert registry.exists(
        "system.screenshot"
    )

    assert registry.exists(
        "system.info"
    )

    assert registry.exists(
        "app.open"
    )

    assert registry.exists(
        "input.mouse_click"
    )

    assert registry.exists(
        "input.type_text"
    )

    assert registry.exists(
        "browser.open_url"
    )

    assert registry.exists(
        "file.delete"
    )


def test_delete_file_is_dangerous():

    registry = build_default_registry()

    command = registry.get(
        "file.delete"
    )

    assert command["risk"] == "dangerous"

    assert (
        command["requires_confirmation"]
        is True
    )