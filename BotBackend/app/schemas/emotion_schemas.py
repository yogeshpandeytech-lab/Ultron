"""Request/response schemas — validation FastAPI/Pydantic handle itself."""

from pydantic import BaseModel, Field, field_validator


class EmotionRequest(BaseModel):
    text: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="User have to detect emotion in Hindi/Hinglish/English text and classify emotion",
        examples=["tum kabhi meri baat sunte hi nahi ho"],
    )

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Text field is empty or contains only whitespace")
        return value.strip()


class EmotionScore(BaseModel):
    label: str
    score: float


class EmotionResponse(BaseModel):
    original_text: str
    detected_language: str
    translated_text: str
    emotion: str
    confidence: float
    all_scores: dict[str, float]
    processing_time_ms: float


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str
    models_loaded: bool


class ErrorResponse(BaseModel):
    error: str
    detail: str
    request_id: str
