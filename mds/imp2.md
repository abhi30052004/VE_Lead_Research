# VE Lead Research — Pass 2: GitHub Public Company Signals

Implement one end-to-end feature in the existing repository. Collect public
GitHub repository activity for a corroborated company organization, save it
through the existing evidence pipeline, and display it below Research Sources
& Evidence.

Inspect git status and the Pass 1 diff first. Preserve uncommitted changes.
Use the current code as the source of truth. Run the existing focused tests
as a baseline before editing.

## 1. Match the company to a GitHub organization

- Reuse A3's canonical profile URLs, Pass 1 normalization, and existing
  company identity evidence.
- Start with GitHub organization candidates already discovered by A3.
  Confirm the organization through the public GitHub API before collecting
  repositories. A URL such as github.com/example can refer to a user or
  an organization.
- Require a trusted association, such as an explicit link from the verified
  company website or a GitHub organization website field matching the
  verified company domain. Preserve which evidence proved the association.
- A name or handle match alone is an unresolved candidate. Do not collect
  or publish its activity under the lead's company.

## 2. Collect and persist activity

- Add a small GitHub REST adapter under backend/app/services/providers/.
  Reuse the existing provider manager for timeouts, caching, request budgets,
  and usage logs. Use anonymous public access in the first implementation.
- Collect at most three non-fork, non-archived public repositories per
  matched organization. Use a bounded query and label timestamps precisely,
  for example "last pushed" when the source field is pushed_at. Omit the
  date if GitHub did not provide it.
- Persist repository name, a short source description when available,
  source URL, observed activity timestamp, retrieval time, and the
  organization match evidence. Use stable source IDs for deduplication.
- Integrate after A3 profile matching and before report evidence is assembled.
  Keep results scoped to the current run. A cache hit may reuse public data,
  but the saved finding must still be attributed to the current run.
- Record a genuine empty response, a rate limit, and a timeout distinctly.
  Keep the rest of the research job usable on provider failure. A profile
  discovered without a collection attempt remains LINK_ONLY.
- Treat repository activity as a technical signal. Keep it out of
  credibility, risk, and opportunity scoring in this pass. Check that
  generic evidence counts or coverage rules do not change scores indirectly.

## 3. Show saved findings in the report

- Reuse existing report and evidence types where possible. If needed, add
  an optional/default-empty public_company_signals field. Use the saved
  report payload and existing evidence store without a new table unless
  the current persistence model cannot represent the result.
- Build findings from current-run, company-matched evidence. Validate every
  source reference. If evidence is excluded by the report builder, omit
  the dependent finding and record the reason. Keep entity validation intact.
- Mount PublicCompanySignals immediately after SourcesEvidence in
  frontend/src/components/CompanyReport.tsx. Show repository, description,
  last-push date when available, and a View evidence action using existing
  citation navigation.
- Keep the GitHub collection outcome in the source audit. Avoid presenting
  the same platform as a duplicate LINK_ONLY row after a recorded attempt.
  Opening a saved report must not call GitHub.
- For older reports, render gracefully when the new field is absent. For a
  new report with no collected signals, show a concise empty state.

## 4. Verify the change

Add mocked coverage for:
- A corroborated organization producing up to three cited findings.
- A same-name organization or personal account producing no company findings.
- Rate limit, timeout, and empty results appearing with accurate source status.
- Retry/cache reuse without duplicated findings or prior-run evidence leakage.
- Old reports loading and View evidence resolving to the correct source.
- The same lead retaining its existing scores and triage after GitHub
  enrichment.

Run the full backend pytest suite, frontend tests, and frontend production
build. Report exact commands, pass/fail/skipped counts, and warning text.
If a suite cannot run, state the blocker and run the independent checks.

Return changed files, one example report from a mocked end-to-end run,
test results, and any remaining questions. Keep Playwright configuration,
Render deployment, other social collectors, and CRM integration outside
this pass.