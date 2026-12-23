"""A task that hit a failed step leaves a lesson; a similar later goal gets it in its prompt."""
import asyncio

from app.services import task_lessons as tl


class _FakeRedis:
    def __init__(self):
        self.items = []

    async def lpush(self, key, value):
        self.items.insert(0, value)

    async def ltrim(self, key, start, end):
        self.items = self.items[start:end + 1]

    async def expire(self, key, seconds):
        pass

    async def lrange(self, key, start, end):
        return self.items[start:end + 1]


def test_lesson_is_kept_and_found_for_a_similar_goal(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(tl, "get_redis", lambda: fake)
    history = [
        {"action": "app.close", "parameters": {"app": "calculator"}, "ok": False},
        {"action": "system.run", "parameters": {"command": "taskkill calc"}, "ok": True},
    ]
    asyncio.run(tl.remember_lesson("2", "close the calculator app", history, completed=True))
    found = asyncio.run(tl.lessons_for("2", "please close calculator now"))
    text = tl.format_lessons(found)
    assert "failed: app.close(calculator)" in text and "what worked: system.run(taskkill calc)" in text
    assert asyncio.run(tl.lessons_for("2", "open notepad")) == []


def test_a_clean_run_teaches_nothing():
    assert tl.lesson_from("open notepad", [{"action": "app.open", "ok": True}], completed=True) is None
