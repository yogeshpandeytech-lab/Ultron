"""A failed mood guess must not stop the request: it is treated as neutral and classification goes on."""
import asyncio
import logging
from types import SimpleNamespace

from app.core.exceptions import ProviderError
from app.providers.classifiers.main_query_classifer_pipeline import MainQueryClassifierPipeline


def test_emotion_failure_does_not_fail_the_request(caplog):
    pipe = MainQueryClassifierPipeline.__new__(MainQueryClassifierPipeline)  # skip loading real models
    pipe.logger = logging.getLogger("test_emotion")
    pipe.gibberish_query = SimpleNamespace(predict=lambda q: SimpleNamespace(is_gibberish=False, has_partial_gibberish=False))
    pipe.abuse_detection_model = SimpleNamespace(predict=lambda q: SimpleNamespace(is_safe=True))

    async def broken_emotion(text):
        raise RuntimeError("model called a tool")

    async def no_status(*args, **kwargs):
        return None

    pipe.emotion_detection = SimpleNamespace(run=broken_emotion)
    pipe._emit_status = no_status

    with caplog.at_level(logging.WARNING):
        try:
            asyncio.run(pipe.process_query("fetch plugin se https://example.com padho", "2"))
        except ProviderError as exc:
            raise AssertionError(f"the safety step still fails the request: {exc}")
        except Exception:
            pass  # later steps need real services; only the safety step is under test

    assert "treating the message as neutral" in caplog.text
