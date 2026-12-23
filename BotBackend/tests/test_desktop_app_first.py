"""Apps with a desktop program and a website open as the desktop app first, with the site as fallback."""
from app.nexus.application.fast_router import FastIntentRouter
from app.nexus.application.policy import NexusPolicyService, web_version_of
from app.nexus.application.registry import build_default_registry
from app.nexus.domain.actions import NexusAction


def test_open_whatsapp_tries_the_desktop_app():
    step = FastIntentRouter().match_plan("open whatsapp")[0]
    assert step.action == "app.open"


def test_policy_adds_the_website_as_fallback():
    checked = NexusPolicyService(registry=build_default_registry()).validate(NexusAction(action="app.open", parameters={"app_name": "WhatsApp"}))
    assert checked.parameters["web_url"] == "https://web.whatsapp.com"
    plain = NexusPolicyService(registry=build_default_registry()).validate(NexusAction(action="app.open", parameters={"app_name": "notepad"}))
    assert "web_url" not in plain.parameters


def test_web_only_sites_still_open_in_the_browser():
    assert FastIntentRouter().match_plan("open youtube")[0].action == "browser.open_url"
    assert web_version_of("Teams.exe") == "https://teams.microsoft.com"
