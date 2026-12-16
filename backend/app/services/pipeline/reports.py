from __future__ import annotations

import io
import os
import re
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

from app.schemas.reports import CompanyReport, ReportFinding, ReportSource
from app.services.pipeline.report_content import SCORE_LABELS


def status_label(status: str) -> str:
    return status.replace("_", " ").capitalize()


def _assessment(item: ReportFinding) -> str:
    values = [status_label(item.status)]
    if item.severity:
        values.append(item.severity.title())
    if item.confidence is not None:
        values.append(f"{item.confidence:.0%} confidence")
    return " · ".join(values)


def _overview(report: CompanyReport) -> str:
    return " · ".join(filter(None, [
        report.company.domain, report.company.country, report.company.industry, report.job.status.title(),
    ]))


def _decision_lines(report: CompanyReport) -> list[str]:
    if not report.triage:
        return ["Decision pending."]
    triage = report.triage
    lines = [f"{triage.tier} risk · {triage.action}"]
    if triage.insufficient_data:
        lines.append("Insufficient evidence for an automated decision.")
    if triage.override_reason:
        lines.append(f"Human review reason — {triage.override_reason}")
    return lines


def _source_counts(report: CompanyReport) -> str:
    totals = report.source_summary
    if totals is None:
        return "Source attempts were not recorded for this run."
    return (f"Sources attempted: {totals.attempted} · Successful: {totals.successful} · Partial: {totals.partial} · "
            f"Restricted: {totals.restricted} · Failed: {totals.failed} · Nothing found: {totals.not_found} · "
            f"Verified evidence sources: {totals.verified_evidence}")


def _utc(value: datetime) -> str:
    value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _no_link(source: ReportSource) -> str:
    if source.direct_link:
        return ""
    return " · No direct record link" + (f" · Record {source.record_id}" if source.record_id else "")


def _source_line(source: ReportSource) -> str:
    return (f"{source.category} · {source.collection_method} · via {source.provider} · {_utc(source.retrieved_at)} · "
            f"{status_label(source.status)} · {source.confidence:.0%} confidence{_no_link(source)}")


def _md(value: str) -> str:
    return re.sub(r"([\\|\[\]_*<>~#])", r"\\\1", " ".join(value.split()))


def _md_link(ref: str, source: ReportSource) -> str:
    if not source.direct_link:
        return _md(ref)
    target = source.url.replace("<", "%3C").replace(">", "%3E").replace(" ", "%20")
    return f"[{_md(ref)}](<{target}>)"


def render_markdown_report(report: CompanyReport) -> str:
    sources = {source.reference: source for source in report.sources}

    def table(findings: list[ReportFinding]) -> list[str]:
        rows = ["| Finding | Assessment | Sources |", "|---|---|---|"]
        for item in findings:
            refs = ", ".join(_md_link(ref, sources[ref]) for ref in item.references)
            rows.append(f"| **{_md(item.label)}** — {_md(item.detail)} | {_md(_assessment(item))} | {refs or '—'} |")
        return rows + [""]

    lines = [f"# Company Intelligence Report — {_md(report.company.name)}", "", _md(_overview(report)), ""]
    if report.research_metadata:
        meta = report.research_metadata
        dur = f"{meta.duration_seconds:g}s" if meta.duration_seconds is not None else "N/A"
        provs = ", ".join(meta.providers_used) if meta.providers_used else "deterministic"
        lines.extend([
            f"*Research date:* {meta.research_date.date().isoformat()} · *Duration:* {dur} · "
            f"*Status:* {meta.completion_status} · *Providers:* {_md(provs)} · "
            f"*Evidence consistency check:* {'Passed' if meta.fact_check_passed else 'Partial'}",
            "",
        ])
    lines.extend(["## Executive summary", "", *table(report.executive_summary),
             "## Risk assessment and recommendation", "", *(_md(line) + "  " for line in _decision_lines(report)), ""])
    if report.scores:
        lines.extend(["| Metric | Score / 100 |", "|---|---:|"])
        for key, label in SCORE_LABELS.items():
            lines.append(f"| {label} | {format(getattr(report.scores, key), 'g') if getattr(report.scores, key) is not None else 'Unassessed'} |")
        lines.append("")
    for section in [*report.sections, *report.intelligence_sections]:
        lines.extend([f"## {section.title}", "", *table(section.findings)])
    lines.extend(["## Cross-verification", "", *table(report.verification)])
    if report.score_factors:
        lines.extend(["### Score drivers", "", *table(report.score_factors)])
    if report.unavailable_sections:
        lines.extend(["## Information not available", "",
                      *(f"- **{_md(item.title)}** — {_md(item.reason)}" for item in report.unavailable_sections), ""])
    if report.limitations:
        lines.extend(["## Research limitations", "", *(f"- {_md(item)}" for item in report.limitations), ""])
    if report.important_sources:
        lines.extend(["## Important sources", ""])
        for ref in report.important_sources:
            source = sources[ref]
            lines.append(f"- {_md_link(ref, source)} — {_md(source.title)} ({status_label(source.status)})")
        lines.append("")
    if report.sources or report.source_activity:
        lines.extend(["## Research Sources & Evidence", "", _md(_source_counts(report)), ""])
    if report.source_activity:
        lines.extend(["| Source | Category | Status | Calls | Note |", "|---|---|---|---:|---|"])
        lines.extend(f"| {_md(row.source)} | {_md(row.category)} | {status_label(row.status)} | {row.attempts} | {_md(row.reason or '—')} |"
                     for row in report.source_activity)
        lines.append("")
    if report.sources:
        lines.extend([*(f"- {_md_link(s.reference, s)} — {_md(s.title)} ({_md(_source_line(s))})" for s in report.sources), ""])
    for row in report.source_activity:
        for profile in row.profiles:
            if profile.collected:
                lines.extend([f"### {_md(row.source)} collected details", ""])
            for item in profile.collected:
                lines.extend([f"- **{_md(item.section.title())}**: {_md(item.text)}", f"  Source: {_md(item.url)}; {_md(item.method)}; collected {_md(item.retrieved_at)}."])
    lines.append("Workflow completion and evidence consistency checks do not establish comprehensive coverage.")
    lines.append(f"> {_md(report.disclaimer)}")
    return "\n".join(lines) + "\n"


def _report_fonts() -> tuple[str, str, list[str]]:
    from reportlab import rl_config

    directories = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
                   Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/truetype/noto"),
                   *(Path(path) for path in rl_config.TTFSearchPath)]
    for name, candidates in (
        ("VEBody", ("DejaVuSans.ttf", "Vera.ttf")),
        ("VEHead", ("DejaVuSans-Bold.ttf", "VeraBd.ttf")),
        ("VEIndic", ("NotoSansDevanagari-Regular.ttf", "Nirmala.ttf")),
    ):
        if name in pdfmetrics.getRegisteredFontNames():
            continue
        for filename in candidates:
            path = next((directory / filename for directory in directories if (directory / filename).is_file()), None)
            if path:
                pdfmetrics.registerFont(TTFont(name, str(path)))
                break
    fallback = ["VEIndic"] if "VEIndic" in pdfmetrics.getRegisteredFontNames() else []
    return "VEBody", "VEHead", fallback


def render_pdf_report(report: CompanyReport) -> bytes:
    body_font, heading_font, fallback_fonts = _report_fonts()
    styles = getSampleStyleSheet()
    title = ParagraphStyle("ReportTitle", parent=styles["Title"], fontName=heading_font, fontSize=19, leading=24,
                           alignment=0, textColor=colors.HexColor("#111827"), spaceAfter=8)
    heading = ParagraphStyle("ReportHeading", fontName=heading_font, fontSize=11.5, leading=15,
                             textColor=colors.HexColor("#24358a"), spaceBefore=8, spaceAfter=4, keepWithNext=True)
    body = ParagraphStyle("ReportBody", fontName=body_font, fontSize=8.4, leading=11.5,
                          textColor=colors.HexColor("#273248"), allowWidows=0)
    caption = ParagraphStyle("ReportCaption", parent=body, fontSize=7.5, leading=10,
                             textColor=colors.HexColor("#48546b"))
    header = ParagraphStyle("ReportTableHeader", parent=caption, fontName=heading_font)
    number = ParagraphStyle("ReportNumber", parent=body, alignment=TA_RIGHT)
    source_index = {source.reference: source for source in report.sources}
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, title=f"Company Intelligence Report — {report.company.name}",
                            leftMargin=42, rightMargin=42, topMargin=36, bottomMargin=38)
    story = []

    def plain(text: str, font: str = body_font) -> str:
        if not fallback_fonts:
            return escape(text)
        faces = [(name, pdfmetrics.getFont(name).face.charWidths) for name in [font, *fallback_fonts]]
        def font_for(char: str) -> str:
            return next((name for name, glyphs in faces if ord(char) in glyphs), font)
        return "".join(escape(segment) if name == font else f"<font name={quoteattr(name)}>{escape(segment)}</font>"
                       for name, chars in groupby(text, font_for) for segment in ["".join(chars)])

    def paragraph(text: str, style: ParagraphStyle = body) -> Paragraph:
        return Paragraph(plain(text, style.fontName), style)

    def link(ref: str) -> str:
        if not source_index[ref].direct_link:
            return escape(ref)
        return f"<link href={quoteattr(source_index[ref].url)} color='#24358a'>{escape(ref)}</link>"

    def grid(rows: list[list[Paragraph]], widths: list[float]) -> LongTable:
        table = LongTable(rows, colWidths=widths, repeatRows=1, hAlign="LEFT", splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#edf1f9")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#c5cee0")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f9fc")]),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]))
        return table

    def findings_table(name: str, findings: list[ReportFinding]) -> None:
        story.append(paragraph(name, heading))
        rows = [[paragraph(cell, header) for cell in ("Finding", "Assessment")]]
        for item in findings:
            references = " · " + ", ".join(link(ref) for ref in item.references) if item.references else ""
            detail = f"<font name={quoteattr(heading_font)}>{plain(item.label, heading_font)}</font> — {plain(item.detail)}"
            rows.append([Paragraph(detail, body), Paragraph(plain(_assessment(item)) + references, caption)])
        story.append(grid(rows, [doc.width * 0.72, doc.width * 0.28]))

    story.append(paragraph("Company Intelligence Report", title))
    story.append(paragraph(f"{report.company.name} · {_overview(report)}"))
    if report.research_metadata:
        meta = report.research_metadata
        dur = f"{meta.duration_seconds:g}s" if meta.duration_seconds is not None else "N/A"
        provs = ", ".join(meta.providers_used) if meta.providers_used else "deterministic"
        story.append(
            paragraph(
                f"Research date: {meta.research_date.date().isoformat()} · Duration: {dur} · "
                f"Status: {meta.completion_status} · Providers: {provs} · "
                f"Evidence consistency check: {'Passed' if meta.fact_check_passed else 'Partial'}",
                caption,
            )
        )
    findings_table("Executive summary", report.executive_summary)
    story.append(paragraph("Risk assessment and recommendation", heading))
    for line in _decision_lines(report):
        story.append(paragraph(line))
    if report.scores:
        headings = [paragraph(label, header) for label in SCORE_LABELS.values()]
        values = [paragraph(f"{format(getattr(report.scores, key), 'g') if getattr(report.scores, key) is not None else 'Unassessed'} / 100", number) for key in SCORE_LABELS]
        story.append(Spacer(1, 4))
        story.append(grid([headings, values], [doc.width / len(headings)] * len(headings)))
    for section in [*report.sections, *report.intelligence_sections]:
        findings_table(section.title, section.findings)
    findings_table("Cross-verification", report.verification)
    if report.score_factors:
        findings_table("Score drivers", report.score_factors)
    if report.unavailable_sections:
        story.append(paragraph("Information not available", heading))
        for item in report.unavailable_sections:
            story.append(paragraph(f"{item.title} — {item.reason}", caption))
    if report.limitations:
        story.append(paragraph("Research limitations", heading))
        for item in report.limitations:
            story.append(paragraph(item, caption))
    if report.important_sources:
        story.append(paragraph("Important sources", heading))
        for ref in report.important_sources:
            source = source_index[ref]
            story.append(Paragraph(f"{link(ref)} — {plain(source.title)} ({status_label(source.status)})", caption))
    if report.sources or report.source_activity:
        story.append(paragraph("Research Sources & Evidence", heading))
        story.append(paragraph(_source_counts(report), caption))
    if report.source_activity:
        rows = [[paragraph(cell, header) for cell in ("Source", "Category", "Status", "Note")]]
        rows.extend([paragraph(cell, caption) for cell in (row.source, row.category, status_label(row.status), row.reason or "—")]
                    for row in report.source_activity)
        story.append(grid(rows, [doc.width * share for share in (0.3, 0.2, 0.15, 0.35)]))
    for source in report.sources:
        story.append(Paragraph(f"{link(source.reference)} — {plain(source.title)} ({plain(_source_line(source))})", caption))
    for row in report.source_activity:
        for profile in row.profiles:
            for item in profile.collected:
                story.append(paragraph(f"{row.source} / {item.section}: {item.text}"))
                story.append(paragraph(f"{item.url} - {item.method} - {item.retrieved_at}", caption))
    story.append(paragraph("Workflow completion and evidence consistency checks do not establish comprehensive coverage.", caption))
    story.extend([Spacer(1, 8), paragraph(report.disclaimer, caption)])

    def footer(canvas, document) -> None:
        canvas.setFont(body_font, 8)
        canvas.setFillColor(colors.HexColor("#48546b"))
        canvas.drawString(document.leftMargin, 20, "Virtual Employee · Company Intelligence")
        canvas.drawRightString(document.pagesize[0] - document.rightMargin, 20, f"Page {document.page}")

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
