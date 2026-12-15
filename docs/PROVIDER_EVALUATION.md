# Provider and tool evaluation

Date: 2026-12-15. Versions, release dates and licences were read from PyPI on that date. **No tool was installed in the application, and no accuracy comparison was run**, because there is no hand-checked live dataset yet. Decisions rest on overlap with what the system already does, licence, maintenance and access rules. Where a cell says "not tested", it was not tested.

## Decision summary

- **Worth adding next:** the public job-board APIs from Greenhouse, Lever and Ashby. They fill a real gap (open vacancies), and all three answered without a key. Waiting for approval, because they would be new outside services.
- **Everything else:** already in use, overlapping, or ruled out by licence or access rules.

## Already in use: keep

| Tool | Latest version (release) | Licence | Cost | Notes |
|---|---|---|---|---|
| HTTPX | 0.29.0 (2026-11) | BSD-3 | Free | Main page fetcher |
| BeautifulSoup | 4.15.0 (2026-06) | MIT | Free | Page parsing |
| Trafilatura | 2.4.0 (2026-11) | Apache-2.0 | Free | Main text extraction |
| Crawl4AI | 0.9.6 (2026-11) | Apache-2.0 | Free | Only for pages that need JavaScript. Historical log: 0 of 4 calls succeeded |
| Playwright | 1.66.0 (2026-12) | Apache-2.0 | Free | Same role. Historical log: 0 of 4 calls succeeded |
| dnspython, RDAP | 2.9.2 (2026-11) | ISC | Free | Domain records |
| Wikidata API | n/a | Public API | Free | Identity support, not legal proof |
| GLEIF | n/a | Public API | Free | Historical log: 8 of 8 live calls succeeded |
| SEC EDGAR | n/a | Public API | Free | Needs a contact User-Agent to be configured |
| Companies House | n/a | Public API | Free key | Needs a key |
| GDELT | n/a | Public API | Free | Unreliable. Historical log: 2 of 12 live calls succeeded |
| Wayback Machine | n/a | Public API | Free | Called directly |
| Tavily | n/a | Commercial | Free tier | Stays disabled until free quota and billing are confirmed |

Historical figures come from the read-only database check in `BASELINE_BENCHMARK.md`. They describe past runs, not the current code.

## Candidates

| Tool | Existing alternative | Latest (release) | Licence | Test result | Decision | Reason |
|---|---|---|---|---|---|---|
| Greenhouse job board API | None | n/a | Public API | HTTP 200 in 1.2 s, 232 jobs for one public board; unknown board returns 404 | **RECOMMENDED, needs approval** | Titles, locations and posting dates with no key. Covers only companies that use it |
| Lever postings API | None | n/a | Public API | HTTP 200 in 2.1 s, 10 jobs on the demo board | **RECOMMENDED, needs approval** | Same |
| Ashby job board API | None | n/a | Public API | HTTP 200 in 1.8 s, 62 jobs | **RECOMMENDED, needs approval** | Same |
| Wikidata SPARQL | Wikidata API | n/a | Public API | Not tested | REJECT | Same data as the API already used |
| DDGS | DuckDuckGo adapter (off) | 9.16.1 (2026-10) | MIT | Not tested | REJECT | DuckDuckGo must stay disabled; must remain experimental |
| googlesearch-python | None | 1.3.0 (2025-01) | MIT | Not tested | REJECT | Scrapes Google results without an authorised API |
| Google News RSS | GDELT | n/a | Google terms | Not tested | HOLD | Could cover GDELT's failures, but commercial-use terms need review first |
| Scrapy, scrapy-playwright | HTTPX crawler | 2.20.0 / 0.0.48 (2026) | BSD-3 | Not tested | REJECT | A second crawler; current one fetches a few pages per company |
| browser-use | Playwright | 1.0.12 (2026-12) | MIT | Not tested | REJECT | Drives a browser with an LLM: more calls and more prompt-injection exposure |
| extruct | Own JSON-LD reader | 0.18.0 (2024-11) | BSD | Not tested | HOLD | Would add microdata and RDFa. Measure on real pages first |
| python-jobspy | None | 1.5.0 (2026-11) | MIT | Not tested | REJECT | Scrapes LinkedIn and Indeed, which the rules forbid |
| webtech | Website text terms | 1.3.4 (2023-10) | GPLv3 | Not tested | REJECT | GPL licence, not updated since 2023 |
| python-Wappalyzer | Website text terms | 0.3.1 (2020-09) | GPLv3 | Not tested | REJECT | GPL licence, not updated since 2020 |
| python-whois | RDAP | 0.9.6 (2025-10) | MIT | Not tested | REJECT | RDAP gives the same facts in a structured form |
| GitHub REST API | Profile link only | n/a | Public API | Not tested | HOLD | Useful for software companies only; low unauthenticated rate limit |
| Octosuite | GitHub REST API | 5.2.0 (2026-10) | MIT | Not tested | REJECT | Investigation tool for people's accounts; more than is needed |
| yfinance | SEC EDGAR | 1.8.0 (2026-11) | Apache-2.0 | Not tested | REJECT | Library is open source, but Yahoo's data terms are not cleared for commercial use |
| waybackpy | Direct Wayback calls | 3.0.6 (2022-03) | MIT | Not tested | REJECT | Wraps an API already called directly |
| YouTube Data API | Profile link only | n/a | Google terms | Not tested | HOLD | Needs a key and quota; subscriber counts add little to lead scoring |
| OpenStreetMap | Registry and website addresses | n/a | ODbL | Not tested | HOLD | Attribution and share-alike duties; small benefit |

## Open gap

Frameworks, CMS and analytics tools are not detected from page code. The report lists only technologies the company names in its own text, and says so. Both ready-made detectors are GPL. A small set of our own checks on already-fetched HTML would be the better route.
