"""Compatibility wrapper delegating report rendering to the unified reporting package."""
from __future__ import annotations

from app.schemas.reports import CompanyReport
from app.services.reporting import (
    build_export_filename,
    normalize_report,
    render_docx_report as _render_docx,
    render_markdown_report as _render_markdown,
    render_pdf_report as _render_pdf,
)


def render_markdown_report(report: CompanyReport, *, allow_logo_network: bool = True) -> str:
    return _render_markdown(normalize_report(report, allow_logo_network=allow_logo_network))


def render_pdf_report(report: CompanyReport, *, allow_logo_network: bool = True) -> bytes:
    return _render_pdf(normalize_report(report, allow_logo_network=allow_logo_network))


def render_docx_report(report: CompanyReport, *, allow_logo_network: bool = True) -> bytes:
    return _render_docx(normalize_report(report, allow_logo_network=allow_logo_network))


__all__ = [
    "build_export_filename",
    "normalize_report",
    "render_docx_report",
    "render_markdown_report",
    "render_pdf_report",
]
