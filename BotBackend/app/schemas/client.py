# app/schemas/client.py
from datetime import datetime
from pydantic import BaseModel, ConfigDict


class ClientDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str | None
    contact: str | None
    requirement: str | None
    user_id: int
    created_at: datetime