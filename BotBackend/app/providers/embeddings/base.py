# app/providers/embeddings/base.py

from abc import ABC, abstractmethod
from typing import Union


class Embedder(ABC):
    """
    Base contract for all embedding providers (BGE-M3, dummy, future providers).

    Every provider that inherits from this MUST implement BOTH methods below,
    with these exact signatures. This is what lets service code (chunking,
    retrieval) depend only on `Embedder` and swap concrete providers via
    factory.py without ever changing call-site code.
    """

    @abstractmethod
    async def embed(self, texts: Union[str, list[str]]) -> dict:
        """
        Embed a list of strings (chunks) or a single string.

        Used mainly at ingestion time — embedding many chunks at once.

        Returns:
            {
                "dense": list[list[float]],   # one dense vector per input text
                "sparse": list[dict],         # one sparse (lexical) weight map per input text
            }
        """
        ...

    @abstractmethod
    async def embed_query(self, query: str) -> dict:
        """
        Embed a single query string.

        Used mainly at retrieval time — embedding the user's question.
        Returns a single vector/map directly, no list-indexing needed by callers.

        Returns:
            {
                "dense": list[float],   # single dense vector
                "sparse": dict,          # single sparse (lexical) weight map
            }
        """
        ...