from datetime import datetime
from typing import Literal
from unicodedata import category
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class KnowledgeBaseName(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, name: object) -> object:
        if isinstance(name, str):
            if any(category(char) in {"Cc", "Cs"} for char in name):
                raise ValueError("Invalid character in name")
            return name.strip()
        return name


class KnowledgeBaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    deletion_state: Literal["active", "deleting"] = "active"
