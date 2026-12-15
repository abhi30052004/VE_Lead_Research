# Before and after comparison

Date: 2026-12-15. Before is commit `d15b5db`. After is batch 13. **Every figure is mocked or offline, except page speed.** One live lead was run but not checked for accuracy, so live accuracy, real speed and provider success rates are unknown.

| Measure | Before | After | Test |
|---|---|---|---|
| Official website correct, or correctly absent | 11 of 11 | 11 of 11 | 11 company types |
| Evidence rows | 70 | 50 | 11 company types |
| Duplicate evidence rows | 23 | 4 | 11 company types |
| Ambiguous company given a guessed website | Yes | No | "Apex Solutions" |
| Average research coverage | 67.8 | 67.8 | 100 companies |
| Invented citations, evidence from another company | 0 | 0 | 100 companies |
| A4, A7 and A8 runs each when a registry stays down | 3 | 1 | Workflow test |
| A4, A7 and A8 runs each when a registry recovers | 3 | 2 | Workflow test |
| Report sections with findings or a stated reason | 6 | 17 | Report tests |
| CSV import, database trips for 100 leads | about 703 | about 12 | Counted on SQLite plus locks; about 190 s and 3 s at 0.27 s per trip (calculated, not timed) |
| Backend tests passing | 178 | 483 | Full suite |
| Frontend unit tests passing | 12 | 19 | Full suite |
| Browser tests passing | 5 of 12 | 18 of 18 | Mocked API, with the owner's uncommitted sidebar edit |

The "before" figures for the 11 company types use the corrected benchmark data. The first published run had a fault in its test data.

## Page speed (batch 10)

Measured on 2026-12-15 from the office PC against the real database, read-only. Each figure is the middle of three requests, without the sign-in check. Before is commit `ecf3d00`.

| Request | Before | After |
|---|---|---|
| Dashboard | 2.11 s | 0.54 s |
| Leads list | 1.06 s | 0.28 s |
| Companies list | 1.10 s | 0.28 s |
| Company page | 1.82 s | 1.08 s |
| Company history | 1.30 s | 0.55 s |
| Research progress | 2.34 s | 1.38 s |
| Health check | 7.42 s | 1.67 s |

- **Sign-in check, added to every request except health:** 6 database trips before, 1 after. At 0.27 seconds each, about 1.6 s before and 0.3 s after. Calculated, not timed.
- **Submitting a new lead:** 32 trips before, 10 after. About 8.6 s before and 2.7 s after. Calculated, not timed, because timing it would create test leads.
- Reports saved before batch 9 need two extra queries each time they open, so the company and progress pages are faster for new research.

## Acceptance targets

| Target | Result |
|---|---|
| 95% website discovery accuracy | Met on 11 mocked cases only. Live: not measured |
| 95% factual accuracy on hand-checked facts | **Not measured.** Needs real companies with checked facts |
| No invented facts or URLs | Met in mocked tests |
| Every significant fact has a source | Met in tests: every finding in the new sections must cite a source |
| No evidence from another company | Met in mocked tests |
| No paid requests, no model or provider fallback | Met: enforced and tested |
| Better verified coverage | **Not shown.** Coverage scores did not change; the report now shows more of what was already collected |
| Fewer duplicate requests and evidence | Met in mocked tests |
| 20 to 30% faster | **Not measured.** Mocked runs take about 0.3 s either way and say nothing about live speed |

## Costs to watch

- A company with a job board costs one extra provider call, about 1 to 1.5 seconds in four live reads.
- Saving evidence makes two more database reads per row.
- Building a report reads the provider log once more.
- Each page blocked by robots.txt now counts as one of the job's 40 provider calls, because a request was made.

None of these has been measured on Neon.
