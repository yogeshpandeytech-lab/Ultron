from __future__ import annotations

from functools import lru_cache

from app.config import settings


@lru_cache(maxsize=1)
def _get_tokenizer():
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(settings.EMBEDDING_MODEL_NAME)


def token_count(text: str) -> int:
    """
    Token count using the same tokenizer BGE-M3 embeds with, so chunk-size
    limits reflect what actually gets fed to the embedder instead of an
    approximate word count.
    """
    text = text.strip()
    if not text:
        return 0
    return len(_get_tokenizer().encode(text, add_special_tokens=False))
