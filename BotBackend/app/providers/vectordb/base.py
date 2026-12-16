from abc import ABC, abstractmethod


class VectorDB(ABC):
    @abstractmethod
    async def upsert(self, *, workspace_id: str, doc_id: str,
                     texts: list[str], vectors: list[list[float]]) -> None: ...

    @abstractmethod
    async def search(self, *, workspace_id: str, vector: list[float],
                     top_k: int) -> list[dict]: ...
