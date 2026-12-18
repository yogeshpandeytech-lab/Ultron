"""An app on the owner's Deny-List is off limits to the backend's own screen tools too."""

from app.core import owner_privacy
from app.nexus.infrastructure.windows_background import TargetBinding, _private_refusal


def _window(title: str, process: str) -> TargetBinding:
    return TargetBinding(pid=1, start_time=0, hwnd=1, title=title, process_name=process)


def test_denied_app_is_refused_and_others_are_not():
    owner_privacy.set_denylist(["Signal", " ", "salary"])
    try:
        assert _private_refusal(_window("Chat", "signal.exe"))["blocked"] == "owner_denylist"
        assert _private_refusal(_window("Salary 2026 - Excel", "excel.exe"))["blocked"] == "owner_denylist"
        assert _private_refusal(_window("Untitled - Notepad", "notepad.exe")) is None
    finally:
        owner_privacy.set_denylist([])
    assert _private_refusal(_window("Chat", "signal.exe")) is None
