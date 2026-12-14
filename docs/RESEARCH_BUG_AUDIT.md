# Microsoft research failure: browser audit and fixes

Date: 14 December 2026

## Live reproduction and outcome

Signed into the running local site through Playwright using the application's demo sign-in. No API fixtures were used for the live walkthrough. The original Microsoft / US job reproduced the screenshot: FAILED at 85%, current stage WAITING_FOR_WORKER, and an unexpected `budget` argument exception presented as a queue outage.

Started one **new** Microsoft research run through the Company Intelligence **Research again** button against the patched API on port 8001. The original failed job was preserved. The new job reached **COMPLETED / 100%**, with a reported duration of **151.61 seconds**. A subsequent independent browser read confirmed the persisted result. The initial browser response watcher timed out, so completion is based on the independent read, not that watcher.

The completed report has **MEDIUM / REVIEW**, insufficient data and 40% research coverage. Completion means the pipeline finished; it does not mean every finding was verified.

## Fixed bugs

1. **Follow-up research crashed at 85%.** A1 received unsupported `budget`, omitted required `country`, and expected three return values instead of two. A2 and A3 had similar incompatible calls and return shapes. Calls now match the actual agent contracts, including the current website report for legal and reputation research.
2. **Follow-up search silently failed.** The search function received the database twice and omitted job attribution. Fixed its call and duplicate-query handling. Reputation follow-up now also runs when search returned no attributable results.
3. **Worker failures appeared as queue outages.** The dispatcher retained a stale QUEUED object while eager execution updated the same job through another session. It now refreshes and locks the job before handling delivery failure, preserving accepted/running/terminal states and their original errors. Genuine broker failures remain retryable.
4. **Eager execution returned stale status.** Refresh the job after successful inline execution so API responses reflect the worker's current status. This additional fix is regression-tested; the long live run used the process loaded before this final adjustment.
5. **Programming errors were retried as transient failures.** TypeError now follows the non-recoverable worker failure path.
6. **Failed progress promised automatic recovery.** Historical FAILED / WAITING_FOR_WORKER records display as failed execution, with a failure-colored progress bar, an Ended timestamp and appropriate retry guidance.
7. **Unfinished reports claimed fact-check success.** Metadata no longer defaults to a passed fact check. The UI labels non-finalized research accordingly instead of showing “Completed: FAILED” and “Passed”.
8. **Live progress opened an unauthenticated SSE request.** Native EventSource cannot supply the PAT header required by this endpoint. Removed that redundant request and retained authenticated two-second polling, which stops on terminal status.

## Remaining issues observed

- Groq requests to the configured GPT-OSS models returned **HTTP 400** during the patched live run. The deterministic fallback allowed completion. The provider response cause has not been established or fixed.
- Website auto-discovery did not verify Microsoft's public website. Search providers Tavily and SearXNG were disabled in the inspected configuration. No provider quotas or credentials were changed.
- Reputation findings included similarly named or related entities, such as Microsoft Mobile and Microsoft Ireland. These findings need review; this audit does not certify the report's factual accuracy.
- Eager execution runs research inside the HTTP request and can leave the initiating UI waiting for minutes. Moving execution to the existing Celery worker deployment remains an operational follow-up.
- Existing failed records retain historical errors in the database. No bulk data repair was performed.

## Browser coverage

Visited the dashboard, original and new research progress, company intelligence, lead intake, review queue, reports, evidence, conflicts, opportunities, provider administration and settings. Inspected rendered content and captured screenshots. The review did not submit human verdicts, remove leads, change provider settings or test every export format. The core screens had no uncaught page errors during this walkthrough.

Screenshots (local, ignored by Git): `frontend/artifacts/live-dashboard.png`, `live-progress.png`, `live-microsoft-after.png`.

## Automated verification

- Targeted backend suite: **24 passed, 8 skipped**. Database integration cases require a separately configured TEST_DATABASE_URL; no destructive fixtures were run against the application database.
- Frontend unit tests: **19 passed** (existing jsdom navigation warnings remain).
- Playwright: existing **10 checks passed**; **2 new desktop/mobile failed-job regressions passed** after correcting the test URL matcher.
- Production frontend build and Git whitespace checks passed.

The existing backend on port 8000 was not stopped. The patched verification backend used port 8001 without startup recovery. Restart the normal backend and worker processes to ensure all changes are loaded before retrying historical jobs.
