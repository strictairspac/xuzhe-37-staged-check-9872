from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.inputs import Payload
from src.domain.trays import Publication, TrayPayload


class BatchCreate(BaseModel):
    """Accept either a tray order (new) or the legacy CHECK exercise.

    Both payload shapes share no fields, so a strict union picks the right
    model without ambiguity and keeps the documented flow working.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=100)
    data: TrayPayload | Payload


class ConstraintBatchCreate(BaseModel):
    """Legacy single-table CHECK exercise (kept for existing clients)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=100)
    data: Payload


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_id: UUID


class PublishCreate(Publication):
    pass
