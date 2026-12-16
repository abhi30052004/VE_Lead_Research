from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=1, max_length=256)

    @field_validator("username")
    @classmethod
    def strip_username(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Username is required")
        return cleaned


class UserInfo(BaseModel):
    id: UUID
    email: str
    full_name: str
    role: str
    is_active: bool
    csrf_token: str | None = None


class LoginResponse(BaseModel):
    expires_at: datetime
    user: UserInfo
    csrf_token: str


class PasswordRotateRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=12, max_length=256)


class TokenCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    scopes: list[Literal["read", "write", "admin", "mcp:read", "mcp:write"]] = Field(
        default_factory=lambda: ["read", "write"], min_length=1
    )
    expires_in_hours: int | None = Field(default=720, ge=1, le=8760)


class TokenListItem(BaseModel):
    id: UUID
    name: str
    scopes: list[str]
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class TokenCreatedResponse(BaseModel):
    token: str
    token_info: TokenListItem
