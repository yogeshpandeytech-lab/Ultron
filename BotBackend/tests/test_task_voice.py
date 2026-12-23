"""The short spoken line after a task (services/task_voice.py)."""

from app.services.task_voice import line_for


def test_lines_say_what_happened_and_why():
    assert line_for("Volume 70 percent karo", {"type": "nexus.task.completed"}) == "Volume 70 percent karo: ho gaya."
    failed = line_for("Morning briefing", {"type": "nexus.task.failed",
                                          "summary": "Planner error: PROVIDER_ERROR: All providers failed."})
    assert failed.startswith("Morning briefing nahi ho paaya. Wajah: AI model abhi jawab nahi de rahe")
    other = line_for("Notepad kholo", {"type": "nexus.task.failed", "summary": "Notepad window not found. Tried twice."})
    assert other == "Notepad kholo nahi ho paaya. Wajah: Notepad window not found."
    waiting = line_for("Teams message", {"type": "nexus.task.clarification", "question": "Kaunse Neeraj ko?"})
    assert waiting == "Teams message ke liye aapka jawab chahiye: Kaunse Neeraj ko?"
