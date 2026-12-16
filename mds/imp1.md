Implement Pass 1 of the VE Lead Research public company sources improvement.
Use the current repository and existing research workflow. The audit baseline
was main at b18195a84bd9b5561a50243ebe16785f2d59e16d. Inspect the current
branch and diff before editing, and adapt to any newer code.

1. Fix A3 profile discovery.
   - Share platform URL normalization between website extraction, A3, and
     source activity wherever practical.
   - Support canonical company profile URLs for LinkedIn, Facebook, Instagram,
     X, YouTube, and GitHub. Classify review and directory links separately.
   - Replace the global len(profiles_out) < 4 condition with discovery driven
     by missing enabled platforms. Reuse the existing shared search budget.
   - Preserve company identity checks. A same-name result alone stays a
     candidate. A restricted official website must not prevent permitted
     fallback discovery when an eligible provider and budget are available.

2. Fix evidence direction and attribution.
   - Distinguish an official website's outbound profile link from a profile
     backlink actually observed on the platform or returned by an approved API.
   - Preserve outbound links as LINK_ONLY in the source audit and exclude
     them from the verified-backlink scoring factor. Keep existing weights
     and the rest of the scoring policy.
   - For the backlink factor, cite the specific evidence that proved it.
   - Distinguish budget skips and provider failures from a completed search
     that returned zero results. Preserve existing report compatibility.

3. Fix Playwright and Crawl4AI result accounting in crawl.py.
   - Derive success from HTTP status, extracted content, and page classification.
   - Record blocked, missing, inaccessible, and empty renders truthfully.
   - Keep unusable browser results out of the successful page cache.
   - Only let a usable Crawl4AI result short-circuit the next eligible
     renderer. Preserve all existing restriction and rate-limit stops.
   - Leave browser rendering disabled by default and keep Render deployment
     and provider credentials unchanged.

4. Run focused regression tests with fixtures or mocks.
   - Four existing profiles do not suppress discovery of a missing enabled one.
   - A restricted homepage can still yield corroborated fallback profile links.
   - An unrelated company with a similar name does not gain verified evidence.
   - An outbound-only link is visible but earns no verified-backlink points.
   - Budget exhaustion and genuine zero results produce distinct outcomes.
   - Blocked or empty browser output never reports collection success or
     enters the successful page cache.
   - Existing saved reports still render.

Stop after Pass 1. Return the changed files, test commands and actual results,
configuration changes if any, and a short before-and-after fixture comparison.
Leave GitHub data collection, the new report section, and the Chromium pilot
for their respective passes.