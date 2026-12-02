from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    observation_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    verdict: str = Field(pattern=r"^(release|rewrite)$")
    note: str = Field(min_length=8, max_length=600)


class CheckoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capacity: int = Field(ge=0, le=500)
    cards: list[str] | None = Field(default=None, max_length=6)


class ReleaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observation_ids: list[str] = Field(min_length=1, max_length=5000)


class ApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=8, max_length=600)


class HandoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=8, max_length=600)


class EventItem(BaseModel):
    id: int
    kind: str
    payload: dict[str, Any]
    confirmed_at: datetime


class RevisionState(BaseModel):
    run_id: UUID
    status: str
    manual: bool
    boundaries: dict[str, Any] | None
    cards: list[str]
    validation: dict[str, Any] | None
    active: bool
    releases: list[dict[str, Any]]
    retained: list[dict[str, Any]]
    held: list[str]
    proposal: dict[str, Any] | None
    capacity: dict[str, Any] | None
    corrections: int
    recalibrated: dict[str, Any] | None
