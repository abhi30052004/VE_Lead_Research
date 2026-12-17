"""Shared branding, typography, and color palette for VE – AI Lead Research reports."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

APP_TITLE = "VE – AI Lead Research"
BRAND_PUBLISHER = "Virtual Employee"
REPORT_SUBTITLE = "Company Intelligence Report"


def resolve_ve_logo_path() -> Path | None:
    """Locate the Virtual Employee logo asset without failing if moved."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "frontend" / "src" / "assets" / "ve-logo.png"
        if candidate.is_file():
            return candidate
        backend_asset = parent / "app" / "assets" / "ve-logo.png"
        if backend_asset.is_file():
            return backend_asset
    return None


@dataclass(frozen=True)
class BrandPalette:
    bg_white: str = "#FFFFFF"
    surface_subtle: str = "#F8FAFC"
    surface_muted: str = "#F1F5F9"
    border_subtle: str = "#E2E8F0"
    border_strong: str = "#CBD5E1"
    text_primary: str = "#0F172A"
    text_secondary: str = "#475569"
    text_muted: str = "#64748B"
    accent_mint: str = "#00C4A7"
    accent_mint_dark: str = "#0F766E"
    accent_mint_soft: str = "#ECFDF5"
    accent_mint_border: str = "#A7F3D0"
    accent_link: str = "#4F46E5"
    risk_low_fg: str = "#0F766E"
    risk_low_bg: str = "#ECFDF5"
    risk_med_fg: str = "#B45309"
    risk_med_bg: str = "#FFFBEB"
    risk_high_fg: str = "#B91C1C"
    risk_high_bg: str = "#FEF2F2"


PALETTE = BrandPalette()


@dataclass(frozen=True)
class TypographySpec:
    # Inter with clean sans-serif fallbacks
    docx_font_family: str = "Inter"
    report_title_pt: float = 22.0
    company_name_pt: float = 18.0
    section_heading_pt: float = 13.5
    body_pt: float = 10.0
    supporting_pt: float = 9.0
    line_height_factor: float = 1.35


TYPOGRAPHY = TypographySpec()
