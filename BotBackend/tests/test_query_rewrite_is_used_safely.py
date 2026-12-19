"""The rewritten search query must be real phrases, never raw JSON or a model's scratchpad."""

import pytest

from app.core.exceptions import ProviderError
from app.services.pipeline.query_preprocessing_service import _usable_text
from app.services.routes.chat_service import ChatService

LEAK = "Here's a thinking process:\n\n1. **Analyze User Input:**\n   - Query: 225"


def test_rewrite_is_parsed_or_dropped():
    fix = ChatService._sanitize_rewrite
    assert fix(None, '["what is the loading bay named"]', "q") == ["what is the loading bay named"]
    assert fix(None, '["price of pro", "does enterprise have sso"]', "q") == ["price of pro", "does enterprise have sso"]
    assert fix(None, "loading bay name", "q") == ["loading bay name"]
    for bad in (LEAK, "", None, "[broken", "x" * 400, '{"query": "parcel shelf"}'):
        assert fix(None, bad, "original question") == ["original question"]


def test_scratchpad_moves_on_to_the_next_model():
    assert _usable_text("<think>hmm</think>[\"a\"]", "m") == '["a"]'
    for bad in (LEAK, "", None):
        with pytest.raises(ProviderError):
            _usable_text(bad, "m")
