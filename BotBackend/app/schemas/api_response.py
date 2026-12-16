from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """Standard JSON envelope returned by every API endpoint."""

    success: bool
    message: str
    status_code: int
    data: Optional[T] = None
    error_code: str | None = None
    errors: Any = None
