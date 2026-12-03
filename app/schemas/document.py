from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, computed_field


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    knowledge_base_id: UUID
    filename: str
    content_type: str
    file_size: int
    status: Literal["pending", "processing", "completed", "failed"]
    deletion_state: Literal["active", "deleting"] = "active"
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def error_message(self) -> str | None:
        return "Document processing failed" if self.status == "failed" else None
