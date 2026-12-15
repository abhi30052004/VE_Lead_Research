# Before and after comparison

Date: 2026-12-15. Before is commit `d15b5db`. After is batch 7. **Every figure here is mocked or offline.** No live research was run, so live accuracy, real speed and provider success rates are unknown.

| Measure | Before | After | Test |
|---|---|---|---|
| Official website correct, or correctly absent | 11 of 11 | 11 of 11 | 11 company types |
| Evidence rows | 70 | 52 | 11 company types |
| Duplicate evidence rows | 23 | 6 | 11 company types |
| Ambiguous company given a guessed website | Yes | No | "Apex Solutions" |
| Average research coverage | 67.8 | 67.8 | 100 companies |
| Invented citations, evidence from another company | 0 | 0 | 100 companies |
| A4, A7 and A8 runs each when a registry stays down | 3 | 1 | Workflow test |
| A4, A7 and A8 runs each when a registry recovers | 3 | 2 | Workflow test |
| Report sections with findings or a stated reason | 6 | 17 | Report tests |
| Backend tests passing | 178 | 338 | Full suite |
| Frontend unit tests passing | 12 | 16 | Full suite |
| Browser tests passing | 5 of 12 | 16 of 18 | Mocked API, with the owner's uncommitted sidebar edit |

The "before" figures for the 11 company types use the corrected benchmark data. The first published run had a fault in its test data.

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

- Saving evidence makes two more database reads per row.
- Building a report reads the provider log once more.
- Each page blocked by robots.txt now counts as one of the job's 40 provider calls, because a request was made.

None of these has been measured on Neon.
