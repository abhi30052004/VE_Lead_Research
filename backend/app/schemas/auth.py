from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

from app.core.security import validate_password_strength

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(raw: str) -> str:
    cleaned = (raw or "").strip().lower()
    if not cleaned or len(cleaned) > 255 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Please enter a valid email address")
    return cleaned


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, v: str) -> str:
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return normalize_email(v)

    @field_validator("password")
    @classmethod
    def check_password_strength(cls, v: str) -> str:
        issues = validate_password_strength(v)
        if issues:
            raise ValueError(f"Password must include {', '.join(issues)}")
        return v

    @model_validator(mode="after")
    def check_passwords_match(self) -> "RegisterRequest":
        if self.password != self.confirm_password:
            raise ValueError("Passwords do not match")
        return self


class LoginRequest(BaseModel):
    username: str = Field(..., validation_alias=AliasChoices("username", "email"), min_length=1, max_length=255)
    password: str = Field(..., min_length=1, max_length=256)
    remember_me: bool = False

    @field_validator("username")
    @classmethod
    def strip_username(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Email or username is required")
        return cleaned


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=256)


class ResendVerificationRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return normalize_email(v)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str) -> str:
        return normalize_email(v)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=10, max_length=256)
    new_password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)

    @field_validator("new_password")
    @classmethod
    def check_password_strength(cls, v: str) -> str:
        issues = validate_password_strength(v)
        if issues:
            raise ValueError(f"Password must include {', '.join(issues)}")
        return v

    @model_validator(mode="after")
    def check_passwords_match(self) -> "ResetPasswordRequest":
        if self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match")
        return self


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    email: str | None = Field(default=None, min_length=3, max_length=255)

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = " ".join(v.strip().split())
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return normalize_email(v)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=1, max_length=256)
    confirm_password: str = Field(..., min_length=1, max_length=256)

    @field_validator("new_password")
    @classmethod
    def check_password_strength(cls, v: str) -> str:
        issues = validate_password_strength(v)
        if issues:
            raise ValueError(f"Password must include {', '.join(issues)}")
        return v

    @model_validator(mode="after")
    def check_passwords_match(self) -> "ChangePasswordRequest":
        if self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match")
        return self


class UserInfo(BaseModel):
    id: UUID
    username: str | None = None
    email: str
    pending_email: str | None = None
    full_name: str
    role: str
    is_active: bool
    is_email_verified: bool = False
    created_at: datetime | None = None
    last_login_at: datetime | None = None
    csrf_token: str | None = None


class LoginResponse(BaseModel):
    expires_at: datetime
    refresh_expires_at: datetime | None = None
    remember_me: bool = False
    user: UserInfo
    csrf_token: str


class SessionListItem(BaseModel):
    id: UUID
    expires_at: datetime
    revoked_at: datetime | None
    revocation_reason: str | None = None
    last_used_at: datetime | None
    ip_address: str | None = None
    created_at: datetime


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
