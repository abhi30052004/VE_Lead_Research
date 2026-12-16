"""Pass 4 queued Celery + Python Playwright worker validation script.

Intended to run inside the browser-enabled Docker worker container
(INSTALL_BROWSER=true) against an isolated Redis broker and disposable
PostgreSQL database (e.g. hostname `ci-pg`). Never modifies production settings.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import SSRFError, validate_url_ssrf
from app.db.models import Report, ResearchJob
from app.db.session import session_scope
from app.services.orchestrator.intake import intake_lead
from app.services.orchestrator.outbox import recover_outbox_events
from app.services.pipeline.report_content import load_company_report


def _cgroup_memory_mb() -> float | None:
    for path in ("/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory/memory.usage_in_bytes"):
        p = Path(path)
        if p.is_file():
            try:
                return round(int(p.read_text().strip()) / (1024 * 1024), 2)
            except Exception:
                pass
    return None


def _chromium_process_count() -> int:
    try:
        out = subprocess.check_output(["ps", "-eo", "comm"], text=True)
        return sum(1 for line in out.splitlines() if "chrom" in line.lower())
    except Exception:
        return -1


def _wait_for_job(job_id: uuid.UUID, timeout_s: int = 90) -> ResearchJob:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with session_scope() as db:
            job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
            if job and job.status in ("COMPLETED", "PARTIAL", "FAILED", "CANCELLED"):
                db.expunge(job)
                return job
        time.sleep(0.5)
    raise TimeoutError(f"Queued job {job_id} did not finish within {timeout_s}s")


def main() -> int:
    settings = get_settings()
    assert not settings.celery_task_always_eager, "CELERY_TASK_ALWAYS_EAGER must be false for queue validation"

    # Preserve production SSRF validation check
    try:
        validate_url_ssrf("http://169.254.169.254/latest/meta-data", resolve_dns=False)
        raise AssertionError("SSRF guard failed to block metadata IP")
    except SSRFError:
        pass

    baseline_mem_mb = _cgroup_memory_mb()
    chromium_before = _chromium_process_count()

    t0 = time.perf_counter()
    with session_scope() as db:
        outcome = intake_lead(
            db,
            company_name=os.environ.get("PILOT_COMPANY_NAME", "Pilot Corp"),
            website=os.environ.get("PILOT_COMPANY_URL", "https://example.com"),
            country="US",
            industry="Software",
            source="ci_validation",
            idempotency_key=f"pw-pilot-{uuid.uuid4()}",
        )
        job_id = outcome.job.id
        company_id = outcome.company.id
    with session_scope() as db:
        dispatched = recover_outbox_events(db)

    job = _wait_for_job(job_id)
    duration_s = round(time.perf_counter() - t0, 2)

    with session_scope() as db:
        db_job = db.scalar(select(ResearchJob).where(ResearchJob.id == job_id))
        db_company = db_job.company if db_job else None
        report = load_company_report(db, db_job, db_company) if db_job and db_company else None
        report_row = db.scalar(select(Report).where(Report.job_id == job_id, Report.format == "json"))

    # Allow brief moment for child process reaping
    time.sleep(1.0)
    peak_or_post_mem_mb = _cgroup_memory_mb()
    chromium_after = _chromium_process_count()

    summary = {
        "job_id": str(job_id),
        "company_id": str(company_id),
        "dispatched_events": dispatched,
        "job_status": job.status,
        "duration_seconds": duration_s,
        "baseline_cgroup_mb": baseline_mem_mb,
        "post_job_cgroup_mb": peak_or_post_mem_mb,
        "chromium_processes_before": chromium_before,
        "chromium_processes_after": chromium_after,
        "report_saved": report_row is not None,
        "sources_count": len(report.sources) if report else 0,
        "source_activity": [r.model_dump() for r in report.source_activity] if report else [],
    }
    print(json.dumps(summary, indent=2, default=str))
    return 0 if job.status in ("COMPLETED", "PARTIAL") and report_row is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
