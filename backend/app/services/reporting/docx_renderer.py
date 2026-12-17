"""Editable Microsoft Word (.docx) renderer using python-docx."""
from __future__ import annotations

import io
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Mm, Pt, RGBColor
from PIL import Image

from app.services.reporting.branding import APP_TITLE, PALETTE, TYPOGRAPHY, resolve_ve_logo_path
from app.services.reporting.logo_resolver import render_initials_badge_png
from app.services.reporting.normalizer import NormalizedReport


def _rgb(hex_color: str) -> RGBColor:
    h = hex_color.lstrip("#")
    return RGBColor(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _set_cell_shading(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color.lstrip("#")}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_table_borders(table, border_hex: str = PALETTE.border_subtle, *, borderless: bool = False) -> None:
    tbl_pr = table._tbl.tblPr
    val = "none" if borderless else "single"
    sz = "0" if borderless else "4"
    color = "auto" if borderless else border_hex.lstrip("#")
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:left w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:right w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideH w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideV w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'</w:tblBorders>'
    )
    tbl_pr.append(borders)


def _set_cell_margins(cell, top: int = 70, bottom: int = 70, left: int = 100, right: int = 100) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    mar = parse_xml(
        f'<w:tcMar {nsdecls("w")}>'
        f'<w:top w:w="{top}" w:type="dxa"/>'
        f'<w:bottom w:w="{bottom}" w:type="dxa"/>'
        f'<w:left w:w="{left}" w:type="dxa"/>'
        f'<w:right w:w="{right}" w:type="dxa"/>'
        f'</w:tcMar>'
    )
    tc_pr.append(mar)


def _add_hyperlink(paragraph, text: str, url: str, *, font_size_pt: float = 9.0) -> None:
    part = paragraph.part
    r_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)

    new_run = OxmlElement("w:r")
    r_pr = OxmlElement("w:rPr")
    r_fonts = OxmlElement("w:rFonts")
    r_fonts.set(qn("w:ascii"), TYPOGRAPHY.docx_font_family)
    r_fonts.set(qn("w:hAnsi"), TYPOGRAPHY.docx_font_family)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), PALETTE.accent_link.lstrip("#"))
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), str(int(font_size_pt * 2)))
    r_pr.extend([r_fonts, color, underline, sz])
    new_run.append(r_pr)

    t = OxmlElement("w:t")
    t.text = text
    new_run.append(t)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


def _add_page_number_field(run) -> None:
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.extend([fld_begin, instr, fld_sep, fld_end])


def _image_dimensions_inches(png_bytes: bytes, max_in: float) -> tuple[float, float]:
    with Image.open(io.BytesIO(png_bytes)) as img:
        w, h = img.size
    scale = max_in / max(1, max(w, h))
    return (w * scale, h * scale)


def render_docx_report(normalized: NormalizedReport) -> bytes:
    """Render a NormalizedReport into a clean, editable Microsoft Word (.docx) document."""
    doc = Document()

    section = doc.sections[0]
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.left_margin = Mm(16)
    section.right_margin = Mm(16)
    section.top_margin = Mm(18)
    section.bottom_margin = Mm(16)

    # Configure base styles
    normal = doc.styles["Normal"]
    normal.font.name = TYPOGRAPHY.docx_font_family
    normal.font.size = Pt(TYPOGRAPHY.body_pt)
    normal.font.color.rgb = _rgb(PALETTE.text_primary)
    normal.paragraph_format.space_after = Pt(3)
    normal.paragraph_format.line_spacing = 1.25

    h1 = doc.styles["Heading 1"]
    h1.font.name = TYPOGRAPHY.docx_font_family
    h1.font.size = Pt(TYPOGRAPHY.section_heading_pt)
    h1.font.bold = False
    h1.font.color.rgb = _rgb(PALETTE.text_primary)
    h1.paragraph_format.space_before = Pt(10)
    h1.paragraph_format.space_after = Pt(4)
    h1.paragraph_format.keep_with_next = True

    h2 = doc.styles["Heading 2"]
    h2.font.name = TYPOGRAPHY.docx_font_family
    h2.font.size = Pt(10.5)
    h2.font.bold = False
    h2.font.color.rgb = _rgb(PALETTE.accent_mint_dark)
    h2.paragraph_format.space_before = Pt(6)
    h2.paragraph_format.space_after = Pt(2)
    h2.paragraph_format.keep_with_next = True

    # Header (VE logo + app title + company name)
    header = section.header
    hdr_para = header.paragraphs[0]
    ve_logo_path = resolve_ve_logo_path()
    if ve_logo_path:
        try:
            hdr_para.add_run().add_picture(str(ve_logo_path), width=Inches(0.18))
            hdr_para.add_run("  ")
        except Exception:
            pass
    hdr_run = hdr_para.add_run(f"{APP_TITLE}   |   {normalized.company_name}")
    hdr_run.font.name = TYPOGRAPHY.docx_font_family
    hdr_run.font.size = Pt(TYPOGRAPHY.supporting_pt)
    hdr_run.font.color.rgb = _rgb(PALETTE.text_muted)

    # Footer (App title + native PAGE field)
    footer = section.footer
    ftr_para = footer.paragraphs[0]
    ftr_para.alignment = WD_ALIGN_PARAGRAPH.LEFT
    ftr_left = ftr_para.add_run(f"{APP_TITLE} · Confidential Business Intelligence        Page ")
    ftr_left.font.name = TYPOGRAPHY.docx_font_family
    ftr_left.font.size = Pt(TYPOGRAPHY.supporting_pt)
    ftr_left.font.color.rgb = _rgb(PALETTE.text_muted)
    pg_run = ftr_para.add_run()
    pg_run.font.name = TYPOGRAPHY.docx_font_family
    pg_run.font.size = Pt(TYPOGRAPHY.supporting_pt)
    pg_run.font.color.rgb = _rgb(PALETTE.text_muted)
    _add_page_number_field(pg_run)

    # 1. Company Overview Hero
    hero = doc.add_table(rows=1, cols=2)
    hero.alignment = WD_TABLE_ALIGNMENT.LEFT
    _set_table_borders(hero, borderless=True)
    logo_cell, title_cell = hero.rows[0].cells
    logo_cell.width = Mm(18)
    title_cell.width = Mm(160)
    _set_cell_margins(logo_cell, top=0, bottom=40, left=0, right=80)
    _set_cell_margins(title_cell, top=0, bottom=40, left=40, right=0)

    logo_bytes = normalized.logo.image_bytes or render_initials_badge_png(normalized.logo.initials, size=88)
    w_in, h_in = _image_dimensions_inches(logo_bytes, 0.56)
    logo_para = logo_cell.paragraphs[0]
    logo_para.paragraph_format.space_after = Pt(0)
    logo_para.add_run().add_picture(io.BytesIO(logo_bytes), width=Inches(w_in), height=Inches(h_in))

    p_title = title_cell.paragraphs[0]
    p_title.paragraph_format.space_after = Pt(1)
    r_title = p_title.add_run("Company Intelligence Report")
    r_title.font.name = TYPOGRAPHY.docx_font_family
    r_title.font.size = Pt(TYPOGRAPHY.report_title_pt)
    r_title.font.bold = True
    r_title.font.color.rgb = _rgb(PALETTE.text_primary)

    p_comp = title_cell.add_paragraph()
    p_comp.paragraph_format.space_after = Pt(2)
    r_comp = p_comp.add_run(normalized.company_name)
    r_comp.font.name = TYPOGRAPHY.docx_font_family
    r_comp.font.size = Pt(TYPOGRAPHY.company_name_pt)
    r_comp.font.color.rgb = _rgb(PALETTE.text_primary)

    p_meta = title_cell.add_paragraph()
    p_meta.paragraph_format.space_after = Pt(2)
    if normalized.official_website:
        r_ws = p_meta.add_run("Website: ")
        r_ws.font.size = Pt(TYPOGRAPHY.supporting_pt)
        r_ws.font.color.rgb = _rgb(PALETTE.text_secondary)
        _add_hyperlink(p_meta, normalized.official_website, normalized.official_website, font_size_pt=TYPOGRAPHY.supporting_pt)
        r_sep = p_meta.add_run("  ·  ")
        r_sep.font.size = Pt(TYPOGRAPHY.supporting_pt)
        r_sep.font.color.rgb = _rgb(PALETTE.text_secondary)
    meta_str = " · ".join([
        normalized.country_location,
        normalized.industry or "Industry unverified",
        f"Researched {normalized.research_date_iso}",
        normalized.status_label,
    ])
    r_meta = p_meta.add_run(meta_str)
    r_meta.font.size = Pt(TYPOGRAPHY.supporting_pt)
    r_meta.font.color.rgb = _rgb(PALETTE.risk_med_fg if normalized.is_partial else PALETTE.accent_mint_dark)

    if normalized.short_description:
        doc.add_paragraph(normalized.short_description)
    if normalized.registration_details:
        p_reg = doc.add_paragraph("Registration: " + " · ".join(normalized.registration_details))
        for r in p_reg.runs:
            r.font.size = Pt(TYPOGRAPHY.supporting_pt)
            r.font.color.rgb = _rgb(PALETTE.text_secondary)

    # 2. Executive Summary
    doc.add_heading("Executive Summary", level=1)
    exec_tbl = doc.add_table(rows=2, cols=4)
    _set_table_borders(exec_tbl, PALETTE.border_subtle)
    pairs = [
        ("Identity Assessment", normalized.identity_assessment, "Business Credibility", normalized.business_credibility),
        ("Risk Classification", normalized.risk_classification, "Recommended Action", normalized.recommended_action),
    ]
    for r_idx, (k1, v1, k2, v2) in enumerate(pairs):
        row_cells = exec_tbl.rows[r_idx].cells
        for c_idx, val in enumerate((k1, v1, k2, v2)):
            _set_cell_margins(row_cells[c_idx], top=60, bottom=60, left=90, right=90)
            _set_cell_shading(row_cells[c_idx], PALETTE.surface_subtle)
            cp = row_cells[c_idx].paragraphs[0]
            cp.paragraph_format.space_after = Pt(0)
            run = cp.add_run(val)
            run.font.size = Pt(TYPOGRAPHY.supporting_pt if c_idx % 2 == 0 else TYPOGRAPHY.body_pt)
            run.font.color.rgb = _rgb(PALETTE.text_secondary if c_idx % 2 == 0 else PALETTE.text_primary)

    for item in normalized.key_findings:
        src_suffix = f" ({', '.join(item.source_names)})" if item.source_names else ""
        p_f = doc.add_paragraph(f"• {item.label}: {item.detail}{src_suffix}")
        p_f.paragraph_format.space_after = Pt(2)
    for note in normalized.decision_notes:
        p_n = doc.add_paragraph(note)
        for r in p_n.runs:
            r.font.size = Pt(TYPOGRAPHY.supporting_pt)
            r.font.color.rgb = _rgb(PALETTE.text_secondary)

    # 3. Intelligence Scorecard
    if normalized.scorecard:
        doc.add_heading("Intelligence Scorecard", level=1)
        sc_tbl = doc.add_table(rows=2, cols=len(normalized.scorecard))
        _set_table_borders(sc_tbl, PALETTE.accent_mint_border)
        for idx, metric in enumerate(normalized.scorecard):
            c_hdr = sc_tbl.rows[0].cells[idx]
            c_val = sc_tbl.rows[1].cells[idx]
            _set_cell_shading(c_hdr, PALETTE.accent_mint_soft)
            _set_cell_margins(c_hdr, top=60, bottom=60, left=80, right=80)
            _set_cell_margins(c_val, top=60, bottom=60, left=80, right=80)
            ph = c_hdr.paragraphs[0]
            ph.paragraph_format.space_after = Pt(0)
            rh = ph.add_run(metric.label)
            rh.font.size = Pt(TYPOGRAPHY.supporting_pt)
            rh.font.color.rgb = _rgb(PALETTE.text_secondary)
            pv = c_val.paragraphs[0]
            pv.paragraph_format.space_after = Pt(0)
            pv.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            rv = pv.add_run(metric.value_display)
            rv.font.size = Pt(11)
            rv.font.color.rgb = _rgb(PALETTE.text_primary)

    def _render_subsections(section_title: str, subsections: tuple) -> None:
        if not subsections:
            return
        doc.add_heading(section_title, level=1)
        for sub in subsections:
            doc.add_heading(sub.title, level=2)
            tbl = doc.add_table(rows=1 + len(sub.items), cols=3)
            _set_table_borders(tbl, PALETTE.border_subtle)
            widths = (Mm(42), Mm(108), Mm(28))
            headers = ("Signal", "Details", "Status")
            for idx, h_text in enumerate(headers):
                cell = tbl.rows[0].cells[idx]
                cell.width = widths[idx]
                _set_cell_shading(cell, PALETTE.surface_subtle)
                _set_cell_margins(cell, top=55, bottom=55, left=80, right=80)
                cp = cell.paragraphs[0]
                cp.paragraph_format.space_after = Pt(0)
                r = cp.add_run(h_text)
                r.font.size = Pt(TYPOGRAPHY.supporting_pt)
                r.font.color.rgb = _rgb(PALETTE.text_secondary)
            for r_i, item in enumerate(sub.items, start=1):
                for c_i, text in enumerate((item.label, item.detail, item.status)):
                    cell = tbl.rows[r_i].cells[c_i]
                    cell.width = widths[c_i]
                    _set_cell_margins(cell, top=50, bottom=50, left=80, right=80)
                    cp = cell.paragraphs[0]
                    cp.paragraph_format.space_after = Pt(0)
                    r = cp.add_run(text)
                    r.font.size = Pt(TYPOGRAPHY.supporting_pt if c_i == 2 else TYPOGRAPHY.body_pt)
                    r.font.color.rgb = _rgb(PALETTE.text_secondary if c_i == 2 else PALETTE.text_primary)

    # 4. Business Intelligence
    _render_subsections("Business Intelligence", normalized.business_intelligence)

    # 5. Business Opportunities
    if normalized.opportunities or normalized.sales_approach:
        doc.add_heading("Business Opportunities", level=1)
        p_note = doc.add_paragraph(normalized.opportunity_distinction_note)
        for r in p_note.runs:
            r.font.size = Pt(TYPOGRAPHY.supporting_pt)
            r.font.color.rgb = _rgb(PALETTE.text_secondary)
        if normalized.opportunities:
            opp_tbl = doc.add_table(rows=1 + len(normalized.opportunities), cols=3)
            _set_table_borders(opp_tbl, PALETTE.border_subtle)
            widths = (Mm(46), Mm(24), Mm(108))
            for idx, h_text in enumerate(("Service Opportunity", "Priority", "Evidence-Based Rationale")):
                cell = opp_tbl.rows[0].cells[idx]
                cell.width = widths[idx]
                _set_cell_shading(cell, PALETTE.surface_subtle)
                _set_cell_margins(cell, top=55, bottom=55, left=80, right=80)
                cp = cell.paragraphs[0]
                cp.paragraph_format.space_after = Pt(0)
                r = cp.add_run(h_text)
                r.font.size = Pt(TYPOGRAPHY.supporting_pt)
                r.font.color.rgb = _rgb(PALETTE.text_secondary)
            for r_i, opp in enumerate(normalized.opportunities, start=1):
                for c_i, text in enumerate((opp.title, opp.priority, opp.suitability_note)):
                    cell = opp_tbl.rows[r_i].cells[c_i]
                    cell.width = widths[c_i]
                    _set_cell_margins(cell, top=50, bottom=50, left=80, right=80)
                    cp = cell.paragraphs[0]
                    cp.paragraph_format.space_after = Pt(0)
                    r = cp.add_run(text)
                    r.font.size = Pt(TYPOGRAPHY.supporting_pt if c_i == 1 else TYPOGRAPHY.body_pt)
                    r.font.color.rgb = _rgb(PALETTE.text_secondary if c_i == 1 else PALETTE.text_primary)
        if normalized.sales_approach:
            doc.add_paragraph(f"Recommended Sales Approach: {normalized.sales_approach}")
        for action in normalized.next_actions:
            p_act = doc.add_paragraph(f"• Next Action: {action}")
            for r in p_act.runs:
                r.font.size = Pt(TYPOGRAPHY.supporting_pt)
                r.font.color.rgb = _rgb(PALETTE.text_secondary)

    # 6. Risk and Compliance
    _render_subsections("Risk and Compliance", normalized.risk_and_compliance)

    # 7. Research Sources & Limitations
    if normalized.sources or normalized.research_limitations:
        doc.add_heading("Research Sources", level=1)
        for src in normalized.sources:
            p_src = doc.add_paragraph()
            p_src.paragraph_format.space_after = Pt(2)
            r_b = p_src.add_run("• ")
            r_b.font.size = Pt(TYPOGRAPHY.supporting_pt)
            if src.url:
                _add_hyperlink(p_src, src.name, src.url, font_size_pt=TYPOGRAPHY.supporting_pt)
            else:
                r_n = p_src.add_run(src.name)
                r_n.font.size = Pt(TYPOGRAPHY.supporting_pt)
            r_tail = p_src.add_run(f" — {src.category} ({src.status})")
            r_tail.font.size = Pt(TYPOGRAPHY.supporting_pt)
            r_tail.font.color.rgb = _rgb(PALETTE.text_secondary)
        if normalized.research_limitations:
            doc.add_heading("Research Limitations", level=2)
            for lim in normalized.research_limitations:
                p_lim = doc.add_paragraph(f"• {lim}")
                for r in p_lim.runs:
                    r.font.size = Pt(TYPOGRAPHY.supporting_pt)
                    r.font.color.rgb = _rgb(PALETTE.text_secondary)

    p_disc = doc.add_paragraph(normalized.disclaimer)
    p_disc.paragraph_format.space_before = Pt(8)
    for r in p_disc.runs:
        r.font.size = Pt(TYPOGRAPHY.supporting_pt)
        r.font.color.rgb = _rgb(PALETTE.text_muted)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
