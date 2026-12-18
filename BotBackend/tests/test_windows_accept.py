"""A client that vanishes while connecting must not make the server stop listening."""
import subprocess
import sys
import textwrap

import pytest

# Runs in its own process, so patching the event loop cannot leak into other tests.
SCRIPT = """
import asyncio, sys
from asyncio import windows_events
real = windows_events.IocpProactor.accept
left = [2]
def flaky(self, listener):
    if left[0]:
        left[0] -= 1
        f = self._loop.create_future()
        err = OSError(22, "gone", None, 64)
        self._loop.call_soon(lambda: f.cancelled() or f.set_exception(err))
        return f
    return real(self, listener)
windows_events.IocpProactor.accept = flaky
if sys.argv[1] == "fix":
    from app.core.windows_accept import keep_listening_after_failed_accept
    assert keep_listening_after_failed_accept() and keep_listening_after_failed_accept()
async def main():
    async def hello(r, w):
        w.write(b"hi"); await w.drain(); w.close()
    server = await asyncio.start_server(hello, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    await asyncio.sleep(0.3)
    for _ in range(3):
        r, w = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 5)
        assert await r.read() == b"hi"
        w.close()
    server.close()
    print("still listening")
asyncio.run(main())
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows event loop only")
@pytest.mark.parametrize("mode,works", [("plain", False), ("fix", True)])
def test_server_survives_a_client_that_vanishes(mode, works):
    done = subprocess.run([sys.executable, "-c", textwrap.dedent(SCRIPT), mode], capture_output=True, text=True, timeout=60)
    assert ("still listening" in done.stdout) is works, done.stderr[-800:]
