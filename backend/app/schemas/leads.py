from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, Field, field_validator


def _default_country(value: object) -> object:
    """A missing country means "not known": research runs worldwide instead of being refused."""
    return "WORLDWIDE" if value is None or (isinstance(value, str) and not value.strip()) else value


class LeadCreate(BaseModel):
    company_name: str = Field(..., min_length=1, max_length=255)
    website: str | None = Field(default=None, max_length=512)
    business_email: str | None = Field(default=None, max_length=255)
    country: Annotated[str, BeforeValidator(_default_country)] = Field(default="WORLDWIDE", min_length=2, max_length=64)
    industry: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=4000)
    source: str = Field(default="ui", max_length=32)
    idempotency_key: str | None = Field(default=None, max_length=128)
    depth: str = Field(default="standard", pattern="^(quick|standard|deep)$")

    @field_validator("business_email")
    @classmethod
    def validate_email_shape(cls, v: str | None) -> str | None:
        if v is None:
            return None
        val = v.strip().lower()
        if not val:
            return None
        if "@" not in val or "." not in val.split("@", 1)[1]:
            raise ValueError("Invalid business email format")
        return val

    @field_validator("company_name", "country")
    @classmethod
    def strip_required(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


class LeadUpdate(BaseModel):
    website: str | None = Field(default=None, max_length=512)
    industry: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=4000)
    status: str | None = Field(default=None, max_length=32)


class LeadWebhookPayload(BaseModel):
    company_name: str = Field(..., min_length=1, max_length=255)
    website: str | None = Field(default=None, max_length=512)
    business_email: str | None = Field(default=None, max_length=255)
    country: Annotated[str, BeforeValidator(_default_country)] = Field(default="WORLDWIDE", min_length=2, max_length=64)
    industry: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=4000)
    external_event_id: str | None = Field(default=None, max_length=128)
    source: str = Field(default="webhook", max_length=32)
    crm_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("business_email")
    @classmethod
    def validate_email_shape(cls, v: str | None) -> str | None:
        if v is None:
            return None
        val = v.strip().lower()
        if not val:
            return None
        if "@" not in val or "." not in val.split("@", 1)[1]:
            raise ValueError("Invalid business email format")
        return val


class LeadResponse(BaseModel):
    id: UUID
    company_id: UUID
    source: str
    company_name: str
    website: str | None
    contact_email: str | None = None
    country: str
    industry: str | None
    status: str
    latest_job_id: UUID | None = None
    latest_job_status: str | None = None
    triage_tier: str | None = None
    triage_action: str | None = None
    triage_rule: str | None = None
    created_at: datetime
    updated_at: datetime
    # True when intake matched an existing lead and returned its job instead of starting a new one.
    deduplicated: bool = False


class CsvImportErrorItem(BaseModel):
    row: int
    error: str


class CsvImportResult(BaseModel):
    total_rows: int
    created_count: int
    deduplicated_count: int
    failed_count: int
    lead_ids: list[UUID]
    job_ids: list[UUID]
    errors: list[CsvImportErrorItem]
