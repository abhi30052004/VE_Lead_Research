# Complete Pass 4 — Validate the queued Python Playwright worker

Complete the validation blocked on the Windows host. Use an existing Linux
runner with Docker, or add a manually triggered GitHub Actions workflow if
that is the available route. Preserve Passes 1–3 and production configuration.
A workflow definition without a completed run is pending validation.

1. Build the existing worker image with INSTALL_BROWSER=true. Inside the
   container, run scripts/check_worker_runtime.py. Capture the Python
   Playwright import result, Chromium launch result, and versions.

2. Start the test worker with concurrency 1, an isolated Redis broker,
   and an isolated database. Use a disposable Postgres database for the
   queue smoke test if supported by the repo. Use an isolated Neon branch
   for tests that specifically require Neon. Keep credentials in secret
   settings and report which database was used.

3. Submit a lead through the normal intake and queue path with eager mode
   disabled. Compare browser-disabled and browser-enabled runs against the
   controlled delayed-JavaScript fixture. Assert that the final saved report
   gains cited evidence from the browser-enabled run. Keep GitHub mocked
   for this fixture and preserve production URL validation.

4. Check source activity for three cases: HTTP shell followed by successful
   browser extraction, HTTP transport timeout, and restricted HTTP response.
   Report which steps ran, which produced evidence, and the final status.
   Confirm that the restricted response does not trigger browser rendering.

5. Measure baseline and peak memory for the whole worker container, total
   job duration, browser-render time, and process cleanup after repeated
   jobs. Test concurrency 2 only if the concurrency-1 run leaves headroom.

6. Run the previously skipped database tests if the isolated Neon branch
   is available. Keep their results separate from the queue smoke test.
   Report exact commands, test counts, before-and-after saved report evidence,
   and measured resource use. Identify any step that could not run.