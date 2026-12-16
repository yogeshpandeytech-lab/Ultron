from collections import OrderedDict
import logging
from typing import Union, Optional
import torch
from FlagEmbedding import BGEM3FlagModel
from app.config import settings
from app.providers.embeddings.base import Embedder

logger = logging.getLogger(__name__)

_query_embed_cache: OrderedDict[str, dict] = OrderedDict()
_MAX_QUERY_EMBED_CACHE_SIZE = 512


class BGEM3EmbeddingProvider(Embedder):
    """
    BGE-M3 embedding provider — supports dense + sparse hybrid vectors.
    Handles both a single query string and a list of texts (chunks) through
    one entry point, with LRU in-memory query embedding caching and GPU auto-selection.
    """
    def __init__(
        self,
        model_name: Optional[str] = None,
        batch_size: Optional[int] = None,
        max_length: Optional[int] = None,
        use_fp16: bool = True,
    ):
        self.model_name = model_name or settings.EMBEDDING_MODEL_NAME
        self.batch_size = batch_size or settings.EMBEDDING_BATCH_SIZE
        self.max_length = max_length or settings.EMBEDDING_MAX_LENGTH

        device = "cuda" if torch.cuda.is_available() else "cpu"
        logger.info(f"Loading BGEM3FlagModel on device={device}")
        self.model = BGEM3FlagModel(self.model_name, use_fp16=use_fp16, devices=device)

    def embed(
        self,
        texts: Union[str, list[str]],
        batch_size: Optional[int] = None,
        max_length: Optional[int] = None,
    ) -> dict:
        """
        Embed either a single string (user query) or a list of strings (chunks).
        Always returns dense + sparse vectors, normalized so callers don't
        need to branch on input type.
        Returns:
            {
                "dense": list[list[float]],   # one dense vector per input text
                "sparse": list[dict],         # one sparse (lexical) weight map per input text
            }
        """
        input_texts = [texts] if isinstance(texts, str) else texts

        if not input_texts:
            return {"dense": [], "sparse": []}

        output = self.model.encode(
            input_texts,
            batch_size=batch_size or self.batch_size,
            max_length=max_length or self.max_length,
            return_dense=True,
            return_sparse=True,
        )

        return {
            "dense": output["dense_vecs"].tolist(),
            "sparse": output["lexical_weights"],
        }

    def embed_query(self, query: str) -> dict:
        """
        Convenience method for the common single-query retrieval case with in-memory caching.
        Returns a single dense vector + sparse map instead of a list of length 1,
        so callers don't need to index [0] every time.
        """
        normalized_q = (query or "").strip()
        if not normalized_q:
            return {"dense": [], "sparse": {}}

        cached = _query_embed_cache.get(normalized_q)
        if cached is not None:
            return cached

        result = self.embed(normalized_q)
        out = {
            "dense": result["dense"][0],
            "sparse": result["sparse"][0],
        }

        if len(_query_embed_cache) >= _MAX_QUERY_EMBED_CACHE_SIZE:
            _query_embed_cache.popitem(last=False)
        _query_embed_cache[normalized_q] = out

        return out
