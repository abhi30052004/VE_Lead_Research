"""Premium, print-friendly A4 PDF renderer using ReportLab."""
from __future__ import annotations

import io
import os
from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Image as RLImage,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.services.reporting.branding import APP_TITLE, PALETTE, TYPOGRAPHY, resolve_ve_logo_path
from app.services.reporting.logo_resolver import render_initials_badge_png
from app.services.reporting.normalizer import NormalizedFinding, NormalizedReport


def _register_fonts() -> tuple[str, str, str, list[str]]:
    """Register clean sans-serif TTF fonts (Inter -> Segoe UI -> DejaVuSans) with Unicode support."""
    from reportlab import rl_config

    search_dirs = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
        Path("/usr/share/fonts/truetype/inter"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/noto"),
        *(Path(p) for p in rl_config.TTFSearchPath),
    ]
    specs = (
        ("VERegular", ("Inter-Regular.ttf", "segoeui.ttf", "DejaVuSans.ttf", "arial.ttf", "Vera.ttf")),
        ("VEMedium", ("Inter-Medium.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf", "VeraBd.ttf")),
        ("VESemiBold", ("Inter-SemiBold.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf", "VeraBd.ttf")),
        ("VEIndic", ("NotoSansDevanagari-Regular.ttf", "Nirmala.ttf")),
    )
    for name, candidates in specs:
        if name in pdfmetrics.getRegisteredFontNames():
            continue
        for filename in candidates:
            found = next((d / filename for d in search_dirs if (d / filename).is_file()), None)
            if found:
                pdfmetrics.registerFont(TTFont(name, str(found)))
                break

    reg = "VERegular" if "VERegular" in pdfmetrics.getRegisteredFontNames() else "Helvetica"
    med = "VEMedium" if "VEMedium" in pdfmetrics.getRegisteredFontNames() else "Helvetica-Bold"
    semi = "VESemiBold" if "VESemiBold" in pdfmetrics.getRegisteredFontNames() else med
    fallback = ["VEIndic"] if "VEIndic" in pdfmetrics.getRegisteredFontNames() else []
    return reg, med, semi, fallback


def _safe_text(text: str, font: str, fallback_fonts: list[str]) -> str:
    if not fallback_fonts:
        return escape(text)
    faces = [(name, pdfmetrics.getFont(name).face.charWidths) for name in [font, *fallback_fonts] if name in pdfmetrics.getRegisteredFontNames()]
    if not faces:
        return escape(text)

    def font_for(ch: str) -> str:
        return next((name for name, glyphs in faces if ord(ch) in glyphs), font)

    return "".join(
        escape(seg) if name == font else f"<font name={quoteattr(name)}>{escape(seg)}</font>"
        for name, chars in groupby(text, font_for)
        for seg in ["".join(chars)]
    )


def _scaled_rl_image(png_bytes: bytes, max_w: float, max_h: float) -> RLImage:
    reader = ImageReader(io.BytesIO(png_bytes))
    iw, ih = reader.getSize()
    scale = min(max_w / max(1, iw), max_h / max(1, ih))
    return RLImage(io.BytesIO(png_bytes), width=iw * scale, height=ih * scale)


def render_pdf_report(normalized: NormalizedReport) -> bytes:
    """Render a NormalizedReport into a clean, print-friendly A4 PDF."""
    reg_font, med_font, semi_font, fallback_fonts = _register_fonts()
    ve_logo_path = resolve_ve_logo_path()

    # Typography aligned with specification (Title 22pt semibold, Company 18pt medium, Headings 13.5pt medium, Body 10pt regular, Supporting 9pt)
    title_style = ParagraphStyle(
        "VETitle", fontName=semi_font, fontSize=TYPOGRAPHY.report_title_pt, leading=26,
        textColor=colors.HexColor(PALETTE.text_primary), spaceAfter=2,
    )
    company_style = ParagraphStyle(
        "VECompany", fontName=med_font, fontSize=TYPOGRAPHY.company_name_pt, leading=22,
        textColor=colors.HexColor(PALETTE.text_primary), spaceAfter=2,
    )
    heading_style = ParagraphStyle(
        "VEHeading", fontName=med_font, fontSize=TYPOGRAPHY.section_heading_pt, leading=18,
        textColor=colors.HexColor(PALETTE.text_primary), spaceBefore=10, spaceAfter=4, keepWithNext=True,
    )
    subheading_style = ParagraphStyle(
        "VESubheading", fontName=med_font, fontSize=10.5, leading=14,
        textColor=colors.HexColor(PALETTE.accent_mint_dark), spaceBefore=6, spaceAfter=2, keepWithNext=True,
    )
    body_style = ParagraphStyle(
        "VEBody", fontName=reg_font, fontSize=TYPOGRAPHY.body_pt, leading=13.5,
        textColor=colors.HexColor(PALETTE.text_primary), allowWidows=0, spaceAfter=2,
    )
    supporting_style = ParagraphStyle(
        "VESupporting", fontName=reg_font, fontSize=TYPOGRAPHY.supporting_pt, leading=12,
        textColor=colors.HexColor(PALETTE.text_secondary), allowWidows=0, spaceAfter=2,
    )
    table_hdr_style = ParagraphStyle(
        "VETableHdr", fontName=med_font, fontSize=TYPOGRAPHY.supporting_pt, leading=11.5,
        textColor=colors.HexColor(PALETTE.text_secondary),
    )
    score_val_style = ParagraphStyle(
        "VEScoreVal", fontName=med_font, fontSize=11, leading=14, alignment=TA_RIGHT,
        textColor=colors.HexColor(PALETTE.text_primary),
    )

    def p(text: str, style: ParagraphStyle = body_style) -> Paragraph:
        return Paragraph(_safe_text(text, style.fontName, fallback_fonts), style)

    def link_markup(label: str, url: str | None) -> str:
        safe_lbl = _safe_text(label, supporting_style.fontName, fallback_fonts)
        if not url:
            return safe_lbl
        return f"<link href={quoteattr(url)} color={quoteattr(PALETTE.accent_link)}>{safe_lbl}</link>"

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=f"{APP_TITLE} — {normalized.company_name}",
        leftMargin=38,
        rightMargin=38,
        topMargin=52,
        bottomMargin=38,
    )
    story: list = []

    # 1. Company Overview Hero (no cover page)
    company_logo_bytes = normalized.logo.image_bytes or render_initials_badge_png(normalized.logo.initials, size=88)
    company_logo_img = _scaled_rl_image(company_logo_bytes, max_w=42, max_h=42)

    badge_text = "Partial Research Report" if normalized.is_partial else "Completed Research Report"
    badge_color = PALETTE.risk_med_fg if normalized.is_partial else PALETTE.accent_mint_dark
    meta_parts = [
        normalized.country_location,
        normalized.industry or "Industry unverified",
        f"Researched {normalized.research_date_iso}",
        badge_text,
    ]
    website_line = (
        f"Website: {link_markup(normalized.official_website, normalized.official_website)}"
        if normalized.official_website
        else "Website: Not verified"
    )
    hero_right = [
        p("Company Intelligence Report", title_style),
        p(normalized.company_name, company_style),
        Paragraph(
            f"{website_line}  ·  <font color={quoteattr(badge_color)}>{_safe_text(' · '.join(meta_parts), supporting_style.fontName, fallback_fonts)}</font>",
            supporting_style,
        ),
    ]
    hero_table = Table(
        [[company_logo_img, hero_right]],
        colWidths=[52, doc.width - 52],
        hAlign="LEFT",
    )
    hero_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(hero_table)
    if normalized.short_description:
        story.append(p(normalized.short_description, body_style))
    if normalized.registration_details:
        story.append(p("Registration: " + " · ".join(normalized.registration_details), supporting_style))
    story.append(Spacer(1, 4))
    story.append(HRFlowable(width="100%", thickness=0.75, color=colors.HexColor(PALETTE.border_subtle)))

    # 2. Executive Summary
    story.append(p("Executive Summary", heading_style))
    summary_rows = [
        [p("Identity Assessment", table_hdr_style), p(normalized.identity_assessment, body_style),
         p("Business Credibility", table_hdr_style), p(normalized.business_credibility, body_style)],
        [p("Risk Classification", table_hdr_style), p(normalized.risk_classification, body_style),
         p("Recommended Action", table_hdr_style), p(normalized.recommended_action, body_style)],
    ]
    summary_grid = Table(summary_rows, colWidths=[doc.width * 0.22, doc.width * 0.28, doc.width * 0.22, doc.width * 0.28], hAlign="LEFT")
    summary_grid.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(PALETTE.surface_subtle)),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(PALETTE.border_subtle)),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor(PALETTE.border_subtle)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(summary_grid)
    story.append(Spacer(1, 4))
    for item in normalized.key_findings:
        src_suffix = f" ({', '.join(item.source_names)})" if item.source_names else ""
        story.append(p(f"• {item.label}: {item.detail}{src_suffix}", body_style))
    for note in normalized.decision_notes:
        story.append(p(note, supporting_style))

    # 3. Intelligence Scorecard
    if normalized.scorecard:
        story.append(p("Intelligence Scorecard", heading_style))
        hdrs = [p(m.label, table_hdr_style) for m in normalized.scorecard]
        vals = [p(m.value_display, score_val_style) for m in normalized.scorecard]
        score_table = Table([hdrs, vals], colWidths=[doc.width / len(normalized.scorecard)] * len(normalized.scorecard), hAlign="LEFT")
        score_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(PALETTE.accent_mint_soft)),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(PALETTE.accent_mint_border)),
            ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor(PALETTE.border_subtle)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(score_table)

    def _render_finding_subsections(section_title: str, subsections: tuple) -> None:
        if not subsections:
            return
        story.append(p(section_title, heading_style))
        for sub in subsections:
            story.append(p(sub.title, subheading_style))
            rows = [[p("Signal", table_hdr_style), p("Details", table_hdr_style), p("Status", table_hdr_style)]]
            for item in sub.items:
                rows.append([
                    p(item.label, body_style),
                    p(item.detail, body_style),
                    p(item.status, supporting_style),
                ])
            tbl = LongTable(rows, colWidths=[doc.width * 0.24, doc.width * 0.60, doc.width * 0.16], repeatRows=1, hAlign="LEFT", splitInRow=1)
            tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(PALETTE.surface_subtle)),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor(PALETTE.border_strong)),
                ("LINEBELOW", (0, 1), (-1, -1), 0.35, colors.HexColor(PALETTE.border_subtle)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(tbl)

    # 4. Business Intelligence
    _render_finding_subsections("Business Intelligence", normalized.business_intelligence)

    # 5. Business Opportunities
    if normalized.opportunities or normalized.sales_approach:
        story.append(p("Business Opportunities", heading_style))
        story.append(p(normalized.opportunity_distinction_note, supporting_style))
        if normalized.opportunities:
            rows = [[p("Service Opportunity", table_hdr_style), p("Priority", table_hdr_style), p("Evidence-Based Rationale", table_hdr_style)]]
            for opp in normalized.opportunities:
                rows.append([p(opp.title, body_style), p(opp.priority, supporting_style), p(opp.suitability_note, body_style)])
            opp_tbl = LongTable(rows, colWidths=[doc.width * 0.26, doc.width * 0.13, doc.width * 0.61], repeatRows=1, hAlign="LEFT", splitInRow=1)
            opp_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(PALETTE.surface_subtle)),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor(PALETTE.border_strong)),
                ("LINEBELOW", (0, 1), (-1, -1), 0.35, colors.HexColor(PALETTE.border_subtle)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]))
            story.append(opp_tbl)
        if normalized.sales_approach:
            story.append(p(f"Recommended Sales Approach: {normalized.sales_approach}", body_style))
        for action in normalized.next_actions:
            story.append(p(f"• Next Action: {action}", supporting_style))

    # 6. Risk and Compliance
    _render_finding_subsections("Risk and Compliance", normalized.risk_and_compliance)

    # 7. Research Sources & Limitations
    if normalized.sources or normalized.research_limitations:
        story.append(p("Research Sources", heading_style))
        for src in normalized.sources:
            label_link = link_markup(src.name, src.url)
            story.append(Paragraph(f"• {label_link} — {_safe_text(f'{src.category} ({src.status})', supporting_style.fontName, fallback_fonts)}", supporting_style))
        if normalized.research_limitations:
            story.append(p("Research Limitations", subheading_style))
            for lim in normalized.research_limitations:
                story.append(p(f"• {lim}", supporting_style))

    story.append(Spacer(1, 6))
    story.append(p(normalized.disclaimer, supporting_style))

    def _draw_chrome(canvas, document) -> None:
        canvas.saveState()
        page_w, page_h = document.pagesize
        # Header
        header_y = page_h - 30
        x_start = document.leftMargin
        if ve_logo_path:
            try:
                canvas.drawImage(str(ve_logo_path), x_start, header_y - 4, width=14, height=15.4, mask="auto", preserveAspectRatio=True)
                x_start += 19
            except Exception:
                pass
        canvas.setFont(med_font, 8.5)
        canvas.setFillColor(colors.HexColor(PALETTE.text_primary))
        canvas.drawString(x_start, header_y, APP_TITLE)
        canvas.setFont(reg_font, 8)
        canvas.setFillColor(colors.HexColor(PALETTE.text_muted))
        canvas.drawRightString(page_w - document.rightMargin, header_y, normalized.company_name[:48])
        canvas.setStrokeColor(colors.HexColor(PALETTE.border_subtle))
        canvas.setLineWidth(0.5)
        canvas.line(document.leftMargin, header_y - 8, page_w - document.rightMargin, header_y - 8)

        # Footer
        canvas.line(document.leftMargin, 28, page_w - document.rightMargin, 28)
        canvas.setFont(reg_font, 8)
        canvas.setFillColor(colors.HexColor(PALETTE.text_muted))
        canvas.drawString(document.leftMargin, 17, f"{APP_TITLE} · Confidential Business Intelligence")
        canvas.drawRightString(page_w - document.rightMargin, 17, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=_draw_chrome, onLaterPages=_draw_chrome)
    return buffer.getvalue()
