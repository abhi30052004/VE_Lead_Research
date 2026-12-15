# Root cause analysis

Date: 2026-12-15. Covers the 19 historical problems in `improvement.md` Phase 2. IDs refer to `IMPLEMENTATION_PROGRESS.md`, which lists files and tests.

| # | Problem | Root cause | State |
|---|---|---|---|
| 1 | Tavily quota and availability | The free-account check accepts only an explicit pay-as-you-go limit of 0; the account returns none | Left as it is on purpose: Tavily stays off until billing is confirmed |
| 2 | Unreliable company discovery | "Private Limited" style suffixes were not removed, so registry matches failed | Fixed (ER-1) |
| 3 | Wrong official website | First search result accepted, even for ambiguous names and review sites | Fixed (PIPE-14, PIPE-19) |
| 4 | GLEIF pages treated as company websites | No longer occurs. Registry hosts are refused and tested | Not present |
| 5 | Inconsistent domain exclusion | Two separate lists | Fixed (PIPE-19) |
| 6 | Missing Wikidata | Integration exists. The original benchmark data was malformed and hid it | Not present; benchmark corrected |
| 7 | Worker environment differences | API and worker settings match in `render.yaml` | Not confirmed on the live service |
| 8 | Crawl4AI and Playwright availability | Both start locally | Historical calls all failed (0 of 8); needs a live check |
| 9 | Unexpected `budget` argument | Budget was created twice and not passed to every agent | Fixed (PIPE-10) |
| 10 | Groq structured output failures | Groq is disabled, so this cannot be observed | Blocked until the free allowance is confirmed |
| 11 | LLM calls without database or job | Planner did not pass them | Fixed (PIPE-2) |
| 12 | Invalid evidence IDs | Checked on every LLM answer and again before the report | Not present |
| 13 | SEC EDGAR configuration | Needs a contact User-Agent | Configuration, for the owner |
| 14 | GDELT timeouts | The service itself is slow | Handled; now shown as a failed source in each report |
| 15 | Silent provider failures | Source enrichment called a function wrongly and hid the error; the fact-checker dropped the failure list; attempts were never shown | Fixed (PIPE-1, PIPE-4, SRC-1) |
| 16 | Incomplete reports | Data was collected but had no place in the report; archive evidence was always discarded | Fixed (REP-1, REP-2) |
| 17 | Wrong confidence and scores | Reputation points given for nothing; technical failures counted against companies | Fixed (PIPE-6, PIPE-7) |
| 18 | Evidence from other companies | Identity is checked when evidence is stored and when the report is checked | Not present in tests |
| 19 | Stale results | A retry mixed old and new rows; the Common Crawl list was never cached | Fixed (PIPE-9, PIPE-12) |
