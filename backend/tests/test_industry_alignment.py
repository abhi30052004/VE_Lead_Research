from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.db.models import Evidence
from app.schemas.research import WebsiteReport
from app.services.agents.a4_business import _extract_deterministic_business_intel


def _ev(text: str) -> Evidence:
    return Evidence(id=uuid4(), company_id=uuid4(), agent="A3_REPUTATION", title="Profile", url="https://x.example",
                    source_type="reputation_search", excerpt=text, confidence=0.7,
                    retrieved_at=datetime.now(timezone.utc), verification_status="PARTIALLY_VERIFIED")


def _run(stated: str | None, text: str):
    return _extract_deterministic_business_intel(
        company_name="Tata Consultancy Services", country="IN", stated_industry=stated,
        website_report=WebsiteReport(), legal_report=None, reputation_report=None,
        pages=[], primary_sources=[], independent_sources=[_ev(text)],
    )


TCS_TEXT = ("TCS is a global leader in IT services, consulting and business solutions, helping enterprises "
            "with digital transformation and AI.")


def test_form_industry_matches_related_evidence() -> None:
    rep = _run("IT Services & Consulting", TCS_TEXT)
    assert rep.matches_stated_identity is True


def test_genuine_mismatch_still_flagged() -> None:
    rep = _run("Healthcare & Life Sciences", TCS_TEXT)
    assert rep.matches_stated_identity is False


def test_other_or_missing_industry_is_not_checked() -> None:
    assert _run("Other", TCS_TEXT).matches_stated_identity is None
    assert _run(None, TCS_TEXT).matches_stated_identity is None


def test_primary_industry_is_most_supported_label_not_first_match() -> None:
    text = "An AI-assisted consulting firm offering advisory, implementation and managed services."
    assert _run(None, text).industry == "Consulting & Services"


def test_free_text_industry_uses_distinctive_words() -> None:
    assert _run("Marine Engineering", "Leading marine vessel design house.").matches_stated_identity is True
