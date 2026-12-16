import datetime
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field


class IngestTextRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    text: str = Field(min_length=1)


class DocumentResponse(BaseModel):
    id: str
    name: str
    state: str
    chunk_count: int





#Rajendra
class ChunkDetail(BaseModel):
    id: str
    index: int
    text: str
    char_count: int
    state: str = "processing"
    word_count: int
    page_start: int
    page_end: int
    generated_questions: list[str] = Field(default_factory=list)

class ChunkItem(BaseModel):
    type: Literal["chunk"] = "chunk"
    doc_id: str
    chunk_id: str
    chunk_serial_no: int
    text: str
    char_count: int
    word_count: int
    page_start: int
    page_end: int
    is_deleted: bool = False


class QuestionItem(BaseModel):
    type: Literal["question"] = "question"
    doc_id: str
    parent_chunk_id: str
    parent_chunk_serial_no: int
    question: str
    page_start: int
    page_end: int
    is_deleted: bool = False


ChunkOrQuestionItem = Annotated[Union[ChunkItem, QuestionItem], Field(discriminator="type")]


class CollectionChunksViewResponse(BaseModel):
    collection_name: str
    total_items: int
    items: list[ChunkOrQuestionItem]

class DocumentWithChunksResponse(DocumentResponse):
    chunks: list[ChunkDetail]

#----

class EditChunkRequest(BaseModel):
    new_text: str = Field(min_length=1)


class EditChunkResponse(BaseModel):
    status: str
    doc_id: str
    chunk_id: str
    word_count: int | None = None
    message: str | None = None

class BulkEditChunkItem(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    chunk_id: str = Field(alias="qdrantChunkId")
    new_text: str = Field(alias="chunkText", min_length=1)


class BulkEditChunksRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    doc_id: str = Field(alias="qdrantDocId")
    chunks: list[BulkEditChunkItem]


class ChunkEditResult(BaseModel):
    chunk_id: str
    doc_id: str
    status: str
    message: str | None = None


class BulkEditChunksResponse(BaseModel):
    results: list[ChunkEditResult]


class RetryPendingChunksResponse(BaseModel):
    doc_id: str
    retried: int
    completed: int
    still_pending: int
    still_pending_chunk_ids: list[str] = Field(default_factory=list)
    message: str | None = None