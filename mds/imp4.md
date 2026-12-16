# VE Lead Research — Pass 4: Python Playwright Worker Validation

Validate the existing Playwright fallback inside a browser-enabled Docker
Celery worker using local or staging infrastructure. Preserve Passes 1–3
and existing workspace changes. Keep production ENABLE_PLAYWRIGHT=false.
Make only the changes needed to run and verify this pilot.

1. Build and verify the real worker.
   - Inspect backend/Dockerfile, Docker Compose, render.yaml, and
     backend/scripts/check_worker_runtime.py.
   - Build the optional browser-enabled image with INSTALL_BROWSER=true.
   - Start Celery with one worker process and enable Playwright only in
     that local or staging worker. Use an isolated test database and broker.
   - Inside the worker container, run check_worker_runtime.py and confirm
     that Python can import Playwright and launch Chromium. Report the
     versions, exact commands, and startup result.

2. Run research jobs through the normal queue.
   - Use the controlled delayed-JavaScript fixture from Pass 3. Use a test
     transport or isolated setup that preserves production URL validation.
   - Compare the same lead with Playwright disabled and enabled.
   - Verify A1 extraction, A3 profile discovery, saved evidence, and report
     citations. Keep GitHub requests mocked for this fixture unless a separate
     live check is configured.
   - Run normal HTML, restricted response, and empty-render cases to verify
     HTTP-first routing and source accounting.

3. Verify report behavior.
   - Confirm the audit shows both the HTTP-shell attempt and the successful
     browser attempt when recovery works. Explain the final source status.
   - Trace every downstream use of reachable=False for JS_REQUIRED. Verify
     that scores and report wording distinguish a site that responded from
     a site that yielded usable content. Report any mismatch with evidence.

4. Measure worker resources.
   - Capture baseline and peak container memory, including Chromium child
     processes. Record total job duration and browser-render duration.
   - Run repeated jobs and check that browser processes clean up afterward.
   - Keep concurrency at one for the initial run. Test two simultaneous jobs
     only if the measured headroom supports it.
   - Report the measured results and recommend worker memory and concurrency
     using that data.

5. Return the staging validation report.
   Include the exact commands, runtime configuration, pass/fail results,
   memory and timing measurements, before-and-after evidence output, and
   remaining deployment prerequisites. Run the full backend suite after
   changes. Report skipped database tests separately. If Docker, Chromium,
   or the isolated database is unavailable, state which validation is
   blocked and complete the independent checks.