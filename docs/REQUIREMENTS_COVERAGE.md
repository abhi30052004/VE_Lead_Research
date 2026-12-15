# Requirements coverage

Date: 2026-12-15. Source: `mds/improvement.md`. "Done" means built and covered by offline tests.

| Phase | Status | What is left |
|---|---|---|
| 0 Audit | Done | |
| 1 Baseline | Partly done | Live accuracy was never measured |
| 2 Root causes | Partly done | Groq output and browser crawlers need a live check. See `ROOT_CAUSE_ANALYSIS.md` |
| 3 Cleanup | Partly done | Four small items await a decision (B2 to B4, C3, C4 in `CODE_CLEANUP_REPORT.md`) |
| 4 Architecture | Done | |
| 5 Tool evaluation | Partly done | Desk evaluation, except the job-board APIs, which are live-tested and added |
| 6 Identity resolution | Done | |
| 7 Data collection | Partly done | Collection stops on budget limits, not on "enough evidence" |
| 8 Specialised intelligence | Partly done | See below |
| 9 Evidence transparency | Done | Attempts are grouped by source, not listed call by call |
| 10 Groq accuracy | Blocked | Safeguards are in place. Groq is off until the free allowance is confirmed |
| 11 Scoring | Done | |
| 12 Final report | Done | See the mapping below |
| 13 Sources & Evidence section | Done | |
| 14 Performance | Blocked | Needs live runs |
| 15 Security | Done | Except PostgreSQL locking, which needs the test database |
| 16 Before and after | Partly done | Mocked only. See `PERFORMANCE_COMPARISON.md` |
| 17 Final deliverables | Done | |

## Phase 8 gaps

| Item | State |
|---|---|
| Open vacancies | Collected when the website links to a Greenhouse, Lever or Ashby board: count, departments, locations, newest titles and skills named. Other systems are not covered |
| Required skills | Counted from about 50 known skills named in the open vacancies. A vacancy can name a skill without requiring it |
| Hiring trends over time | Not collected. Only the number posted in the last 30 days |
| Social followers, posts, engagement | Not collected. No authorised source. Profile links only |
| CMS, analytics, frameworks from page code | Collected from pages already read, for about 35 known products. Tools loaded later by a tag manager are not seen |
| GitHub activity | Not collected. Profile link only |
| Recurring review themes, ratings | Not collected. Links to public review pages only |
| Rebranding and past services | Collected when `ENABLE_HISTORICAL_CHECKS` is on (off by default). Quotes the title and description of one homepage copy from about three years ago. Past services are not listed separately |

## Phase 12 report sections

| Required | Where it is |
|---|---|
| Executive summary, potential opportunities, lead scoring, research coverage, limitations | Existing sections |
| Company overview; business model; leadership; contacts; hiring; technology; news; customer and employee reputation; website history; growth signals | New sections |
| Products and services; financial | "Business activity", plus the Financial Intelligence box on the web page |
| Legal verification | "Company registry" |
| Social media | "Online presence and reputation" |
| Evidence confidence | Shown on every finding and source |
| Research Sources & Evidence | New section in the web page, Markdown and PDF; `source_activity` and `source_summary` in JSON |
| Missing information | "Information not available", with a reason for each |

## Owner decisions recorded

- The human review page stays removed (confirmed 2026-12-15). The backend API and its tests are kept.
- Tavily and DuckDuckGo stay off. Ollama and SearXNG are removed.
