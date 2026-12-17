"""Comprehensive tests for the unified VE – AI Lead Research report export system."""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import uuid4

import docx
import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.v1.deps import get_current_user
from app.db.models import Company, ResearchJob, User
from app.db.session import get_db
from app.main import app
from app.schemas.reports import (
    CompanyReport,
    IntelligenceSection,
    ReportCompany,
    ReportDecision,
    ReportFinding,
    ReportJob,
    ReportMetadata,
    ReportScores,
    ReportSection,
    ReportSource,
)
from app.services.reporting import (
    build_export_filename,
    normalize_report,
    render_docx_report,
    render_markdown_report,
    render_pdf_report,
)
from app.services.reporting.logo_resolver import clear_logo_cache, is_safe_public_url, resolve_company_logo


def _make_sample_png() -> bytes:
    img = Image.new("RGBA", (64, 64), (0, 196, 167, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_report(
    *,
    company_name: str = "Microsoft Corporation",
    domain: str | None = "microsoft.com",
    country: str = "US",
    industry: str | None = "Enterprise Software & Cloud",
    status: str = "COMPLETED",
    identity_confidence: float = 92.0,
    insufficient_data: bool = False,
    action: str = "PROCEED",
    tier: str = "LOW",
    financial_intelligence: dict | None = None,
    extra_findings: int = 0,
) -> CompanyReport:
    now = datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc)
    sources = [
        ReportSource(
            reference="S1",
            title="Microsoft Official Homepage",
            url="https://www.microsoft.com/",
            source_type="official_website",
            provider="website_crawler",
            category="Website",
            collection_method="Page fetched directly",
            status="VERIFIED",
            confidence=0.95,
            retrieved_at=now,
            evidence_ids=["ev-1"],
            direct_link=True,
        ),
        ReportSource(
            reference="S2",
            title="SEC 10-K Filing",
            url="https://www.sec.gov/edgar/browse/?CIK=0000789019",
            source_type="financial_sec_edgar",
            provider="sec_edgar",
            category="Financial filings",
            collection_method="Public filing API",
            status="VERIFIED",
            confidence=0.98,
            retrieved_at=now,
            evidence_ids=["ev-2"],
            direct_link=True,
        ),
    ]

    def f(label: str, detail: str, ref: str = "S1") -> ReportFinding:
        return ReportFinding(label=label, detail=detail, status="VERIFIED", confidence=0.9, references=[ref])

    business_findings = [
        f("Core Activities", "Cloud computing, enterprise productivity software, and AI platforms [S1]."),
        f("Core Activities", "Cloud computing, enterprise productivity software, and AI platforms [S1]."),  # duplicate
    ]
    for i in range(extra_findings):
        business_findings.append(
            f(f"Product Line {i + 1}", f"Enterprise cloud and developer tooling offering #{i + 1} [S1].")
        )

    sections = [
        ReportSection(key="website", title="Website and domain", findings=[f("Public Website", "Verified corporate website active [S1].")]),
        ReportSection(key="registry", title="Company registry", findings=[f("Legal Entity", "Registered in Washington, USA [S2].", "S2")]),
        ReportSection(key="reputation", title="Online presence and reputation", findings=[f("Market Presence", "Strong enterprise brand recognition [S1].")]),
        ReportSection(key="business", title="Business activity", findings=business_findings),
        ReportSection(key="risk", title="Risk indicators", findings=[f("Compliance", "No material regulatory sanctions identified [S2].", "S2")]),
        ReportSection(key="opportunity", title="Business opportunities", findings=[f("Dedicated Engineering Teams", "High suitability for Virtual Employee remote engineering support [S1].")]),
    ]

    return CompanyReport(
        generated_at=now,
        company=ReportCompany(id="comp-1", name=company_name, domain=domain, country=country, industry=industry),
        job=ReportJob(id="job-1", status=status, completed_at=now),
        executive_summary=[
            f("Verified Enterprise", "Established global technology provider [S1]."),
            f("Strong Filings", "Active SEC reporting entity with 90% confidence [S2].", "S2"),
        ],
        sections=sections,
        verification=[f("Cross-Verification", "Website and registry records align cleanly [S1, S2].", "S1")],
        scores=ReportScores(
            identity_confidence=identity_confidence,
            credibility=88.0,
            risk=12.0,
            opportunity=82.0,
            research_coverage=90.0,
        ),
        score_factors=[f("Identity", "Official domain and SEC filing verified [S1].")],
        triage=ReportDecision(
            tier=tier,
            action=action,
            insufficient_data=insufficient_data,
            rule_fired="LOW_RISK_PROCEED",
            is_override=False,
            override_reason=None,
        ),
        important_sources=["S1", "S2"],
        sources=sources,
        intelligence_sections=[
            IntelligenceSection(
                key="overview",
                title="Company overview",
                findings=[f("Description", "Global cloud and software leader <b>bold</b> [S1].")],
            ),
            IntelligenceSection(
                key="technology",
                title="Technology intelligence",
                findings=[f("Cloud & Stack", "Azure, TypeScript, .NET, Python [S1].")],
            ),
        ],
        financial_intelligence=financial_intelligence,
        research_metadata=ReportMetadata(
            research_date=now,
            duration_seconds=12.4,
            completion_status=status,
            research_outcome="COMPLETE" if status == "COMPLETED" else "LIMITED",
            providers_used=["official_website", "sec_edgar"],
            fact_check_passed=True,
        ),
        limitations=["Public-source research only; private internal contracts are not visible."],
        disclaimer="Public-source research for sales decisions. Confirm material gaps before acting.",
    )


def test_filename_sanitization_and_unicode():
    dt = datetime(2026, 12, 17, tzinfo=timezone.utc)
    assert build_export_filename("Microsoft", dt, "pdf") == "Microsoft_Intelligence_Report_2026-12-17.pdf"
    assert build_export_filename("Acme & Sons Ltd.!", dt, "docx") == "Acme_Sons_Ltd_Intelligence_Report_2026-12-17.docx"
    unicode_name = build_export_filename("Société Générale — München", dt, "md")
    assert unicode_name.endswith("_Intelligence_Report_2026-12-17.md")
    assert "Société_Générale_München" in unicode_name
    long_name = build_export_filename("A" * 120, dt, "pdf")
    assert len(long_name) < 100


def test_completed_partial_and_noise_filtering_across_all_formats():
    report = _make_report(status="COMPLETED", financial_intelligence={"revenue": "$245B FY24", "status": "NOT_AVAILABLE"})
    norm = normalize_report(report, allow_logo_network=False)

    # No [S1] / [S2], no HTML tags, no duplicate findings, no repeated confidence %
    md = render_markdown_report(norm)
    pdf_bytes = render_pdf_report(norm)
    docx_bytes = render_docx_report(norm)

    assert "[S1]" not in md and "[S2]" not in md
    assert "<b>" not in md
    assert "90% confidence" not in md
    assert "VE – AI Lead Research" in md
    assert "Official Company Website" in md and "SEC EDGAR" in md
    assert "| Risk Score | 12 / 100 |" in md
    assert "Potential service suitability is inferred" in md

    assert pdf_bytes.startswith(b"%PDF-")
    assert b"/ToUnicode" in pdf_bytes
    assert b"/Subtype /Link" in pdf_bytes

    doc = docx.Document(io.BytesIO(docx_bytes))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Executive Summary" in full_text
    assert "Intelligence Scorecard" in full_text
    assert "[S1]" not in full_text
    assert len(doc.tables) >= 3

    # Partial report labeling
    partial = _make_report(status="PARTIAL", insufficient_data=True, action="REVIEW", tier="MEDIUM")
    partial_md = render_markdown_report(normalize_report(partial, allow_logo_network=False))
    assert "Partial Research Report" in partial_md
    assert "Recommended Action:** Review" in partial_md


def test_missing_financials_long_unicode_and_large_report():
    report = _make_report(
        company_name="Tata Consultancy Services — दिल्ली & München International Holdings Pvt. Ltd.",
        financial_intelligence=None,
        extra_findings=45,
    )
    norm = normalize_report(report, allow_logo_network=False)
    md = render_markdown_report(norm)
    pdf_bytes = render_pdf_report(norm)
    docx_bytes = render_docx_report(norm)

    assert "Financial Information" not in md
    assert pdf_bytes.startswith(b"%PDF-")
    doc = docx.Document(io.BytesIO(docx_bytes))
    assert any("Tata Consultancy Services" in p.text for tbl in doc.tables for row in tbl.rows for cell in row.cells for p in cell.paragraphs)


def test_logo_security_identity_validation_and_cache(monkeypatch):
    clear_logo_cache()
    assert is_safe_public_url("https://microsoft.com/logo.png") is True
    assert is_safe_public_url("http://127.0.0.1/logo.png") is False
    assert is_safe_public_url("http://169.254.169.254/latest/meta-data") is False
    assert is_safe_public_url("file:///etc/passwd") is False

    # Missing domain / unresolved identity -> neutral placeholder, never guesses unrelated logo
    unresolved = _make_report(domain=None, identity_confidence=10.0)
    res_unresolved = resolve_company_logo(unresolved, allow_network=True)
    assert res_unresolved.is_placeholder is True
    assert res_unresolved.image_bytes is None

    # Failed logo retrieval -> graceful placeholder
    calls = {"count": 0}
    sample_png = _make_sample_png()

    class FakeResponse:
        def __init__(self, status_code: int, content: bytes, url: str, content_type: str = "image/png"):
            self.status_code = status_code
            self._content = content
            self.url = url
            self.headers = {"content-type": content_type}

        def iter_bytes(self):
            yield self._content

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method: str, url: str, **kwargs):
            calls["count"] += 1
            if "apple-touch-icon" in url:
                return FakeResponse(200, sample_png, url)
            return FakeResponse(404, b"", url)

    monkeypatch.setattr(httpx, "Client", FakeClient)
    comp_report = _make_report(company_name="Acme Corp", domain="acme-example-test.com")
    first = resolve_company_logo(comp_report, allow_network=True)
    second = resolve_company_logo(comp_report, allow_network=True)
    assert first.is_placeholder is False
    assert first.image_bytes is not None
    assert second == first
    # Second call served from cache without hitting network again
    assert calls["count"] <= 2


def test_concurrent_exports_succeed_cleanly():
    report = _make_report()

    def export_all(_idx: int):
        norm = normalize_report(report, allow_logo_network=False)
        pdf = render_pdf_report(norm)
        doc_bytes = render_docx_report(norm)
        md = render_markdown_report(norm)
        return pdf.startswith(b"%PDF-"), len(doc_bytes) > 500, "Executive Summary" in md

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(export_all, range(6)))
    assert all(all(item) for item in results)


def test_api_docx_pdf_markdown_endpoints_and_auth_isolation(monkeypatch):
    job_id = uuid4()
    owner_id = uuid4()
    other_id = uuid4()
    company = Company(id=uuid4(), name="Deloitte LLP", normalized_name="deloitte llp", domain="deloitte.com", country="GB")
    job = ResearchJob(id=job_id, company_id=company.id, created_by_user_id=owner_id, status="COMPLETED")
    sample_report = _make_report(company_name="Deloitte LLP", domain="deloitte.com", country="GB")

    class FakeSession:
        def execute(self, stmt):
            class _Res:
                def one_or_none(self_inner):
                    return (job, company)
            return _Res()

        def add(self, obj):
            pass

        def commit(self):
            pass

    monkeypatch.setattr("app.api.v1.reports.load_company_report", lambda db, j, c: sample_report)
    monkeypatch.setattr("app.services.reporting.normalizer.resolve_company_logo", lambda r, allow_network=True: resolve_company_logo(r, allow_network=False))

    owner_user = User(id=owner_id, email="owner@example.com", role="viewer", is_active=True)
    other_user = User(id=other_id, email="other@example.com", role="viewer", is_active=True)

    app.dependency_overrides[get_db] = lambda: FakeSession()
    app.dependency_overrides[get_current_user] = lambda: owner_user
    try:
        client = TestClient(app)
        for fmt, expected_ct, expected_ext in (
            ("pdf", "application/pdf", ".pdf"),
            ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
            ("markdown", "text/markdown", ".md"),
        ):
            res = client.get(f"/api/v1/reports/{job_id}/{fmt}")
            assert res.status_code == 200
            assert expected_ct in res.headers["content-type"]
            assert "Deloitte_LLP_Intelligence_Report_2026-12-17" in res.headers["content-disposition"]
            assert expected_ext in res.headers["content-disposition"]

        # Another non-admin user cannot export owner's report
        app.dependency_overrides[get_current_user] = lambda: other_user
        res_forbidden = client.get(f"/api/v1/reports/{job_id}/docx")
        assert res_forbidden.status_code == 404
    finally:
        app.dependency_overrides.clear()
