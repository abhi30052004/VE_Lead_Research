from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.db.models import Company, Evidence, ResearchJob, Scorecard, TriageDecision
from app.schemas.reports import CompanyReport, ReportEditorialSelection
from app.services.pipeline import report_content
from app.services.pipeline.reports import render_markdown_report, render_pdf_report


def test_company_report_preserves_decision_deduplicates_and_rejects_unrelated_sources(monkeypatch):
    now = datetime.now(timezone.utc)
    company = Company(id=uuid4(), name="TeckValley India Pvt Ltd", domain="teckvalley.com", country="IN")
    job = ResearchJob(id=uuid4(), status="PARTIAL", created_at=now, completed_at=now)

    def evidence(title, url, kind, excerpt=""):
        return Evidence(id=uuid4(), title=title, url=url, source_type=kind, excerpt=excerpt,
                        confidence=0.8, retrieved_at=now, verification_status="VERIFIED")

    homepage = evidence("TeckValley — Présentation", "https://teckvalley.com/", "official_website", "TeckValley India software development.")
    duplicate = evidence("Same website", "https://www.teckvalley.com/?utm_source=test", "official_website")
    unavailable = evidence("404_bg", "https://teckvalley.com/missing", "official_website")
    unrelated = evidence("TeckValley LLC | BBB Complaints", "https://www.bbb.org/us/nj/teckvalley-llc", "reputation_search")
    job.partial_results = {
        "a1_website": {"reachable": True, "evidence_ids": [str(homepage.id), str(duplicate.id), str(unavailable.id)]},
        "a2_legal": {"country": "IN", "coverage_status": "NOT_COVERED"},
        "a3_reputation": {"evidence_ids": [str(unrelated.id)]},
        "a4_business": {"industry": "Software development", "evidence_ids": [str(homepage.id)]},
    }
    score = Scorecard(identity_confidence=72, credibility=60, risk=37, opportunity=50, research_coverage=65, missing_information=[])
    triage = TriageDecision(tier="MEDIUM", action="REVIEW", insufficient_data=False, is_override=False, rule_fired="RISK_THRESHOLD")

    def build(edit=False):
        return report_content.build_company_report(
            company=company, job=job, scorecard=score, triage=triage,
            evidence_items=[homepage, duplicate, unrelated, unavailable], conflicts=[], risk_flags=[], edit=edit,
        )

    fallback = build()
    assert fallback == CompanyReport.model_validate_json(fallback.model_dump_json())
    assert fallback.triage.action == "REVIEW"
    assert fallback.scores.risk == 37
    assert len(fallback.sources) == 1
    assert set(fallback.sources[0].evidence_ids) == {str(homepage.id), str(duplicate.id)}
    assert "outside automated coverage" in fallback.sections[1].findings[0].detail
    assert "BBB" not in fallback.model_dump_json()
    assert "404_bg" not in fallback.model_dump_json()

    monkeypatch.setattr(report_content.llm_manager, "generate_structured",
                        lambda **kwargs: SimpleNamespace(available=True, parsed=ReportEditorialSelection(highlights=[1, 0])))
    edited = build(edit=True)
    assert edited.executive_summary == [fallback.executive_summary[1], fallback.executive_summary[0]]
    assert edited.sections == fallback.sections
    assert edited.scores == fallback.scores
    monkeypatch.setattr(report_content.llm_manager, "generate_structured",
                        lambda **kwargs: SimpleNamespace(available=True, parsed=ReportEditorialSelection(highlights=[999])))
    assert build(edit=True) == fallback

    def unavailable_editor(**kwargs):
        raise TimeoutError("Report editor unavailable")

    monkeypatch.setattr(report_content.llm_manager, "generate_structured", unavailable_editor)
    assert build(edit=True) == fallback
    markdown = render_markdown_report(edited)
    assert markdown.index("Public website") < markdown.index("Registration status")
    assert "| Risk | 37 |" in markdown and "MEDIUM risk · REVIEW" in markdown
    assert "[S1](<" in markdown
    pdf = render_pdf_report(edited)
    assert pdf.startswith(b"%PDF-")
    assert b"/Subtype /Link" in pdf and b"/URI" in pdf and b"/ToUnicode" in pdf
