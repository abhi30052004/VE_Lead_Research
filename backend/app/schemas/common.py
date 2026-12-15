from __future__ import annotations

from typing import Any, TypeVar


T = TypeVar("T")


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
