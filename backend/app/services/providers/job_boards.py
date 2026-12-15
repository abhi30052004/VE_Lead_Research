"""Open vacancies from the official public job-board APIs of Greenhouse, Lever and Ashby (no key needed).

A board is only read when the company's own website links to it. Board names are never guessed from the
company name, because a guess can return another company's vacancies.
"""
from __future__ import annotations

import html
import json
import re
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, unquote

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import sanitize_untrusted_text, validate_url_ssrf
from app.schemas.research import JobBoard
from app.services.pipeline.normalization import normalize_company_name, normalize_domain_psl
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)

BOARD_NAMES = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby"}
_MAX_BYTES = 10_000_000  # full job descriptions: 152 Greenhouse jobs were 1.8 MB, 63 Ashby jobs 2.7 MB
_LEVER_LIMIT = 200
_RECENT = timedelta(days=30)
# Everyday words ("React quickly", "Excel at your job") only count where they stand in a list of skills.
_LISTED = r"(?=\s*[,/);.]|\s+(?:and|or|developer|engineer|skills|experience)\b)"
_SKILLS = {
    "Python": r"(?i:python)", "Java": r"(?i:java)", "JavaScript": r"(?i:javascript)", "TypeScript": r"(?i:typescript)",
    "C#": r"C#", "C++": r"C\+\+", ".NET": r"(?i:\.net|asp\.net)", "PHP": r"PHP", "Ruby": r"Ruby", "Golang": r"(?i:golang)",
    "Rust": r"Rust", "Kotlin": r"(?i:kotlin)", "Swift": r"Swift" + _LISTED, "Scala": r"Scala", "SQL": r"SQL",
    "React": r"React(?:\.?js| Native)|React" + _LISTED, "Angular": r"Angular(?:JS)?", "Vue": r"Vue(?:\.?js)?", "Node.js": r"(?i:node\.?js)",
    "Django": r"(?i:django)", "Spring": r"Spring Boot", "GraphQL": r"(?i:graphql)",
    "AWS": r"AWS|Amazon Web Services", "Azure": r"Azure", "Google Cloud": r"GCP|Google Cloud", "Kubernetes": r"(?i:kubernetes)",
    "Docker": r"(?i:docker)", "Terraform": r"(?i:terraform)", "Linux": r"(?i:linux)",
    "PostgreSQL": r"(?i:postgres(?:ql)?)", "MongoDB": r"(?i:mongodb)", "Snowflake": r"Snowflake", "Databricks": r"(?i:databricks)",
    "dbt": r"dbt", "Kafka": r"(?i:kafka)", "Apache Spark": r"(?i:apache spark|pyspark)", "Airflow": r"Airflow",
    "Machine learning": r"(?i:machine learning)", "PyTorch": r"(?i:pytorch)", "TensorFlow": r"(?i:tensorflow)",
    "Tableau": r"Tableau", "Power BI": r"(?i:power ?bi)", "Looker": r"Looker", "Excel": r"(?:Microsoft|MS) Excel|Excel" + _LISTED,
    "Salesforce": r"(?i:salesforce)", "HubSpot": r"(?i:hubspot)", "SAP": r"SAP", "NetSuite": r"(?i:netsuite)",
    "Workday": r"Workday", "ServiceNow": r"(?i:servicenow)", "Jira": r"(?i:jira)", "Figma": r"Figma", "WordPress": r"(?i:wordpress)",
    "Shopify": r"(?i:shopify)", "Google Analytics": r"(?i:google analytics)", "SEO": r"SEO",
}
_SKILL_PATTERNS = {name: re.compile(rf"(?<![\w.#+-])(?:{pattern})(?![\w#+])") for name, pattern in _SKILLS.items()}
_END = r"(?=[/?#&\"'<>\s\\]|$)"
_LINKS = (
    ("greenhouse", re.compile(r"//(?:boards|job-boards)\.greenhouse\.io/embed/job_(?:board|app)(?:/js)?\?(?:[^\"'<>\s]*?&(?:amp;)?)?for=([\w-]{2,80})", re.I)),
    ("greenhouse", re.compile(r"//(?:boards|job-boards)\.greenhouse\.io/(?!embed\b)([\w-]{2,80})" + _END, re.I)),
    ("greenhouse", re.compile(r"//boards-api\.greenhouse\.io/v1/boards/([\w-]{2,80})" + _END, re.I)),
    ("lever_eu", re.compile(r"//jobs\.eu\.lever\.co/([\w.-]{2,80})" + _END, re.I)),
    ("lever", re.compile(r"//(?:jobs\.lever\.co|api\.lever\.co/v0/postings)/([\w.-]{2,80})" + _END, re.I)),
    ("ashby", re.compile(r"//(?:jobs\.ashbyhq\.com|api\.ashbyhq\.com/posting-api/job-board)/([\w.%-]{2,120})" + _END, re.I)),
)


def find_job_board_links(text: str) -> list[str]:
    """Return `provider:board` for every supported job board linked or embedded in a page."""
    plain = (text or "").replace("\\/", "/")
    found: dict[str, str] = {}
    for provider, pattern in _LINKS:
        for name in pattern.findall(plain):
            link = f"{provider}:{unquote(name).strip()}"
            found.setdefault(link.casefold(), link)
    return list(found.values())[:10]


def _compact(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def belongs_to_company(board: str, company_name: str, domain: str | None) -> bool:
    """A website can also link to a client's or partner's board, so its name must match the company or its domain."""
    name = _compact(board)
    label = (normalize_domain_psl(domain).get("registered_domain") or "").split(".")[0]
    for own in (_compact(normalize_company_name(company_name)), _compact(label)):
        if own and name and (own == name or (min(len(own), len(name)) >= 4 and (own.startswith(name) or name.startswith(own)))):
            return True
    return False


class BoardTooLarge(ValueError):
    pass


def _get_json(url: str) -> Any:
    validate_url_ssrf(url, resolve_dns=False)
    headers = {"User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-info-check)", "Accept": "application/json"}
    with httpx.Client(timeout=get_settings().provider_timeout_seconds, follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url, headers=headers) as response:
            if response.status_code != 200:
                raise httpx.HTTPStatusError(f"HTTP {response.status_code}", request=response.request, response=response)
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > _MAX_BYTES:
                    raise BoardTooLarge("Job board response too large")
    return json.loads(body)


def _date(value: Any) -> datetime | None:
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def _greenhouse(data: Any) -> list[tuple]:
    # A job can sit in more than one department, so count each id once.
    jobs = {job["id"]: (job.get("title"), dept.get("name"), (job.get("location") or {}).get("name"), job.get("first_published"), "")
            for dept in data["departments"] for job in dept.get("jobs") or []}
    return list(jobs.values())


def _greenhouse_full(data: Any) -> list[tuple]:
    rows = []
    for job in data["jobs"]:
        names = [dept.get("name") for dept in job.get("departments") or []]
        rows.append((job.get("title"), names[-1] if names else None, (job.get("location") or {}).get("name"),
                     job.get("first_published"), html.unescape(job.get("content") or "")))
    return rows


def _lever(data: Any) -> list[tuple]:
    rows = []
    for job in data:
        groups = job.get("categories") or {}
        rows.append((job.get("text"), groups.get("department") or groups.get("team"), groups.get("location"), job.get("createdAt"),
                     " ".join([job.get("descriptionPlain") or "", *(part.get("content") or "" for part in job.get("lists") or [])])))
    return rows


def _ashby(data: Any) -> list[tuple]:
    return [(job.get("title"), job.get("department"), job.get("location"), job.get("publishedAt"), job.get("descriptionPlain"))
            for job in data["jobs"] if job.get("isListed", True)]


_SOURCES: dict[str, tuple[str, str, Callable[[Any], list[tuple]]]] = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true", "https://job-boards.greenhouse.io/{}", _greenhouse_full),
    "greenhouse_short": ("https://boards-api.greenhouse.io/v1/boards/{}/departments", "https://job-boards.greenhouse.io/{}", _greenhouse),
    "lever": (f"https://api.lever.co/v0/postings/{{}}?mode=json&limit={_LEVER_LIMIT}", "https://jobs.lever.co/{}", _lever),
    "lever_eu": (f"https://api.eu.lever.co/v0/postings/{{}}?mode=json&limit={_LEVER_LIMIT}", "https://jobs.eu.lever.co/{}", _lever),
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{}", "https://jobs.ashbyhq.com/{}", _ashby),
}


def _provider(source: str) -> str:
    return source.partition("_")[0]


def _top(values: Iterable[Any], size: int) -> dict[str, int]:
    names = (sanitize_untrusted_text(str(value), max_len=80).strip() for value in values if value)
    return dict(Counter(name for name in names if name and name.lower() != "no department").most_common(size))


def _count_skills(rows: list[tuple], board: str) -> dict[str, int]:
    """How many vacancies name each known skill. The company's own product is left out: every advert names it."""
    counts: Counter[str] = Counter()
    for title, _, _, _, description in rows:
        text = f"{title or ''} {re.sub(r'<[^>]+>', ' ', description or '')}"
        counts.update(name for name, pattern in _SKILL_PATTERNS.items() if pattern.search(text))
    own = {name for name in counts if len(_compact(name)) >= 4 and _compact(board).startswith(_compact(name))}
    return dict([(name, count) for name, count in counts.most_common() if name not in own][:10])


def _summarise(source: str, board: str, rows: list[tuple]) -> JobBoard:
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    dated = sorted(((_date(posted) or oldest, str(title or "")) for title, _, _, posted, _ in rows), reverse=True)
    newest = dated[0][0] if dated and dated[0][0] != oldest else None
    titles = [sanitize_untrusted_text(title, max_len=120).strip() for _, title in dated]
    return JobBoard(
        provider=_provider(source), board=board, url=_SOURCES[source][1].format(quote(board)), total=len(rows),
        at_least=source.startswith("lever") and len(rows) >= _LEVER_LIMIT,
        departments=_top((row[1] for row in rows), 6), locations=_top((row[2] for row in rows), 6),
        skills=_count_skills(rows, board),
        recent=sum(when >= datetime.now(timezone.utc) - _RECENT for when, _ in dated),
        newest_titles=list(dict.fromkeys(title for title in titles if title))[:5],
        newest_date=newest.date().isoformat() if newest else None,
    )


def fetch_job_board(db: Session, link: str, *, job_id: uuid.UUID | None = None) -> JobBoard | None:
    """Read one board. Returns None when it is switched off, over budget, missing or unavailable."""
    source, _, board = link.partition(":")
    provider = _provider(source)
    if source not in _SOURCES or not board or not provider_manager.is_provider_configured(provider):
        return None
    key = f"job_board_v2:{link.casefold()}"  # v2 added skills
    cached = provider_manager.get_cached(db, provider, key)
    if cached is not None:
        provider_manager.finalize_reservation(db, None, provider=provider, operation="job_board", job_id=job_id, success=True, cached=True)
        return JobBoard(**cached)
    reservation = provider_manager.reserve_quota(db, provider, job_id=job_id, units=1)
    if reservation is None:
        return None
    endpoint, _, parse = _SOURCES[source]
    url = endpoint.format(quote(board, safe=""))
    started = time.perf_counter()
    try:
        result = _summarise(source, board, parse(provider_manager.execute_with_policy(provider, lambda: _get_json(url), max_retries=1)))
    except Exception as exc:
        missing = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404
        provider_manager.finalize_reservation(
            db, reservation, provider=provider, operation="job_board", job_id=job_id, success=False,
            latency_ms=int((time.perf_counter() - started) * 1000), error=str(exc) or type(exc).__name__,
            affect_health=not missing and not isinstance(exc, BoardTooLarge),  # neither is a provider fault
        )
        logger.info("Job board lookup failed: %s", type(exc).__name__)
        if source == "greenhouse" and isinstance(exc, BoardTooLarge):  # still get the counts, without descriptions
            return fetch_job_board(db, f"greenhouse_short:{board}", job_id=job_id)
        return None
    provider_manager.finalize_reservation(
        db, reservation, provider=provider, operation="job_board", job_id=job_id, success=True,
        latency_ms=int((time.perf_counter() - started) * 1000),
    )
    provider_manager.put_cached(db, provider, key, result.url, result.model_dump(), get_settings().cache_ttl_search_seconds)
    return result


def describe_job_board(board: JobBoard) -> str:
    """One plain sentence, used as the evidence text and in the report."""
    name = BOARD_NAMES[board.provider]
    if not board.total:
        return f"The company's {name} job board lists no open vacancies."
    count = f"{'At least ' if board.at_least else ''}{board.total:,} open {'vacancy' if board.total == 1 else 'vacancies'}"
    recent = f", {board.recent:,} posted in the last 30 days" if board.recent else ""
    return f"{count} listed on the company's {name} job board{recent}."


def format_counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{name} ({count})" for name, count in counts.items())
