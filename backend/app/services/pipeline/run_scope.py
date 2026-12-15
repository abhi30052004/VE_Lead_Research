from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def current_run_cutoff(job: Any) -> datetime:
    """
    Earliest timestamp belonging to the job's current execution.

    A retry keeps earlier runs' rows for audit and clears started_at until a worker claims the job.
    While it waits, the current run has no rows, so the cutoff is "now" rather than created_at.
    """
    if job.started_at is not None:
        return job.started_at
    if getattr(job, "retry_count", 0):
        return datetime.now(timezone.utc)
    return job.created_at
