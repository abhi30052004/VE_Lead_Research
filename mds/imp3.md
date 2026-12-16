# VE Lead Research — Pass 3: Playwright Pilot

Implement and validate the existing Playwright fallback for permitted public
company websites that return a JavaScript shell. Preserve Pass 1 and Pass 2.
Work locally or in an isolated staging runtime. Keep browser rendering off
by default and leave production deployment configuration unchanged.

## 1. Verify the research runtime

- Inspect crawl.py, backend/Dockerfile, render.yaml, the existing browser
  settings, and backend/scripts/check_worker_runtime.py.
- Identify which process actually runs A1 research in the pilot configuration.
  Verify this for separate Celery workers and for any eager execution mode
  used by the project.
- Reuse the optional browser build path. Verify that Chromium launches in
  the same runtime that executes the research job. Record the dependency
  versions and exact commands.

## 2. Improve rendering only where the pilot shows a gap

- Keep the current HTTP-first routing and the existing blocked, restricted,
  not-found, and rate-limit outcomes.
- Enable the browser path only for the pilot's permitted JavaScript-shell
  cases. Reuse the existing crawler and evidence extraction helpers.
- If DOMContentLoaded captures the page before meaningful content appears,
  use a bounded wait for a relevant content condition. Record elapsed time
  and handle a shell that never finishes rendering.
- Count success only when usable evidence was collected. Preserve the
  Pass 1 rules for unsuccessful renders and caching.
- Route any recovered profile links or technology signals through normal
  A1 evidence and A3 matching. Keep GitHub collection and report behavior
  from Pass 2.

## 3. Prove the result

Use a controlled HTML/JavaScript fixture that renders a company name, a
profile link, and a technology signal after a short delay. Run it in an
isolated test environment using the existing test transport or fixture
setup. Preserve production URL validation and restricted-destination rules.

Compare these cases:
1. HTTP-only returns a JavaScript shell with no usable findings.
2. Playwright renders the same fixture and produces cited findings.
3. Normal HTML remains on the HTTP path.
4. Restricted or rate-limited HTTP responses keep their existing status
   without invoking browser rendering.
5. An empty render or timeout stays unsuccessful and is not cached as a
   successful page.

Run the relevant crawler, A1/A3, source activity, and GitHub regression
tests. If an approved public test site is available, run one live smoke
test and report it separately from fixtures. Record browser launch status,
extracted fields, evidence URLs, timings, and peak memory if measurable.

## 4. Return the pilot report

Include changed files, runtime configuration, actual test results, a
before-and-after source activity example, and any remaining deployment
prerequisites. Base the rollout recommendation on measured extraction
quality, latency, and runtime resources. Stop after the pilot.