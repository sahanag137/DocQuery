
from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=5000)
    top_k: int = Field(default=5, ge=1, le=20)


class QuerySource(BaseModel):
    document_id: str | None = None
    filename: str | None = None
    source: str | None = None
    page_number: int | None = None
    page: int | None = None
    chunk_id: int | str | None = None
    chunk_text: str | None = None
    highlight_text: str | None = None
    start_char: int | None = None
    end_char: int | None = None
    score: float | None = None


class QueryResponse(BaseModel):
    answer: str
    sources: list[QuerySource] = Field(default_factory=list)
    retrieved_chunks: int = 0
    message_id: int | None = None
