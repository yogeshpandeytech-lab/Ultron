import uuid
from dataclasses import dataclass, field


@dataclass
class Document:
    name: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)      # processing | ready | failed
    chunk_count: int = 0
    state: str = "processing"
