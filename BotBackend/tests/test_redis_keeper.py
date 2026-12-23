"""The Redis keeper starts the container that publishes the Redis port, or Docker Desktop when Docker is closed."""
import asyncio
import subprocess

from app.services import redis_keeper as rk


def _done(code=0, out=""):
    return subprocess.CompletedProcess([], code, stdout=out, stderr="")


def test_starts_the_stopped_container(monkeypatch):
    calls = []

    def fake_docker(*args, timeout=20.0):
        calls.append(args)
        if args[0] == "info":
            return _done(0, "27.0")
        if args[0] == "ps":
            # Only `ps -a` (all containers) finds it: it is stopped.
            return _done(0, "abc123\n" if "-a" in args else "")
        return _done(0)

    monkeypatch.setattr(rk, "_docker", fake_docker)
    assert rk.start(6379) == "container"
    assert ("start", "abc123") in calls
    assert any("publish=6379" in a for c in calls for a in c)


def test_starts_docker_desktop_when_docker_is_closed(monkeypatch, tmp_path):
    exe = tmp_path / "Docker Desktop.exe"
    exe.write_text("")
    started = []
    monkeypatch.setattr(rk, "_docker", lambda *a, **k: _done(1))
    monkeypatch.setattr(rk, "DOCKER_DESKTOP", exe)
    monkeypatch.setattr(rk, "start_detached", lambda args: started.append(args))
    assert rk.start(6379) == "docker"
    assert started == [[str(exe)]]


def test_does_nothing_without_docker(monkeypatch, tmp_path):
    monkeypatch.setattr(rk, "_docker", lambda *a, **k: None)
    monkeypatch.setattr(rk, "DOCKER_DESKTOP", tmp_path / "missing.exe")
    assert rk.start(6379) == ""


class _FakeRedis:
    def __init__(self, save):
        self.save = save

    async def config_get(self, key):
        return {key: self.save}

    async def config_set(self, key, value):
        self.save = value


def test_turns_on_snapshots_when_redis_does_not_save(monkeypatch):
    fake = _FakeRedis("")
    monkeypatch.setattr(rk, "get_redis", lambda: fake)
    assert asyncio.run(rk.keep_snapshots_on()) is True
    assert fake.save == rk.SNAPSHOT_RULE
    # Already saving: leave the owner's own rule alone.
    fake.save = "3600 1"
    assert asyncio.run(rk.keep_snapshots_on()) is False and fake.save == "3600 1"


def test_leaves_a_running_container_alone(monkeypatch):
    calls = []

    def fake_docker(*args, timeout=20.0):
        calls.append(args)
        return _done(0, "27.0") if args[0] == "info" else _done(0, "abc123\n")

    monkeypatch.setattr(rk, "_docker", fake_docker)
    assert rk.start(6379) == "running"
    assert not any(c[0] == "start" for c in calls)
