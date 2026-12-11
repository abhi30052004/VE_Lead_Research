from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ApiError(BaseModel):
    code: str
    message: str
    details: Any = None


class ApiResponse(BaseModel, Generic[T]):
    success: bool = True
    data: T | None = None
    error: ApiError | None = None
    request_id: str = "-"
    meta: dict[str, Any] = Field(default_factory=dict)


def ok_response(data: Any, request_id: str = "-", meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "success": True,
        "data": data,
        "error": None,
        "request_id": request_id,
        "meta": meta or {},
    }


def error_response(
    code: str,
    message: str,
    request_id: str = "-",
    details: Any = None,
) -> dict[str, Any]:
    return {
        "success": False,
        "data": None,
        "error": {"code": code, "message": message, "details": details},
        "request_id": request_id,
        "meta": {},
    }
