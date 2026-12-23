"""Every request, from any channel, is kept in Redis and read back for the next task."""
import asyncio

from app.services import live_memory


class _FakeRedis:
    def __init__(self):
        self.lists, self.ttl = {}, {}

    async def lpush(self, key, value):
        self.lists.setdefault(key, []).insert(0, value)

    async def ltrim(self, key, start, end):
        self.lists[key] = self.lists[key][start : end + 1]

    async def expire(self, key, seconds):
        self.ttl[key] = seconds

    async def lrange(self, key, start, end):
        return self.lists.get(key, [])[start : end + 1]


def test_requests_from_every_channel_are_kept_newest_first(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(live_memory, "get_redis", lambda: fake)
    asyncio.run(live_memory.remember(2, "voice", "calculator kholo", {"type": "nexus.task.completed", "summary": "Opened"}))
    asyncio.run(live_memory.remember(2, "chat", "battery kitni hai", "Battery 92%"))
    entries = asyncio.run(live_memory.recent(2))
    assert [(e["via"], e["asked"], e["status"]) for e in entries] == [
        ("chat", "battery kitni hai", "answered"),
        ("voice", "calculator kholo", "completed"),
    ]
    assert fake.ttl["ultron:live_memory:2"] == live_memory.KEEP_SECONDS
    prompt = live_memory.format_for_prompt(entries)
    assert prompt.index("calculator kholo") < prompt.index("battery kitni hai")


def test_redis_down_does_not_break_the_request(monkeypatch):
    def boom():
        raise ConnectionError("down")

    monkeypatch.setattr(live_memory, "get_redis", boom)
    asyncio.run(live_memory.remember(2, "task", "notepad kholo", {}))
    assert asyncio.run(live_memory.recent(2)) == []


def test_back_references_are_spotted():
    assert live_memory.refers_to_earlier("wahi file dobara kholo")
    assert live_memory.refers_to_earlier("do the same again")
    assert not live_memory.refers_to_earlier("use chrome to open youtube")
    assert not live_memory.refers_to_earlier("notepad kholo")


def test_questions_about_earlier_requests_are_spotted():
    assert live_memory.refers_to_earlier("maine pehle kya kaha tha")
    assert live_memory.refers_to_earlier("what did I ask you last time")
    assert not live_memory.refers_to_earlier("pehle notepad kholo phir chrome")


def test_questions_about_earlier_requests_are_answered_from_memory():
    assert live_memory.asks_about_earlier("maine pehle kya kaha tha, mere pichle 3 kaam batao")
    assert live_memory.asks_about_earlier("show my last 5 tasks")
    assert not live_memory.asks_about_earlier("wahi file dobara kholo")
    assert live_memory.wanted_count("mere pichle 3 kaam batao") == 3
    entries = [
        {"at": 1, "via": "approval", "asked": "calculator band karo", "status": "completed", "result": "Closed CalculatorApp"},
        {"at": 0, "via": "chat", "asked": "calculator band karo", "status": "waiting_confirmation", "result": "Confirm?"},
    ]
    text = live_memory.describe_recent(entries, 3)
    assert "Closed CalculatorApp" in text and "Confirm?" not in text and text.startswith("Aapke pichle 1 kaam")
