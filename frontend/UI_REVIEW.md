# Frontend design and usability review

Reviewed on 14 December 2026 using Chromium through Playwright, desktop (1440 × 1000) and mobile emulation (390 × 664).

## Improvements

| Finding | Change |
| --- | --- |
| Mobile navigation required horizontal scrolling through ten links | Collapsible vertical navigation with an accessible toggle and automatic close after navigation |
| Dashboard lacked a clear hierarchy | Dedicated overview header, consistent spacing, accent KPI cards, stronger typography, and a direct link to all leads |
| Subdued text and triage actions failed contrast checks | Darker secondary text and full-opacity triage labels |
| Lead fields lacked accessible label associations | Associated labels for company, website, depth and notes; named search control |
| CSV import was inaccessible by keyboard | Focusable file input with a visible focus indicator and disabled state while importing |
| Empty lists offered no recovery | Distinct first-use and filtered-empty messages with a clear-filters action |
| Dialog keyboard behavior was incomplete | Shared native dialog with initial focus, focus wrapping, Escape dismissal, focus restoration and background scroll lock |
| Dashboard errors offered no retry | Retry action with pending feedback |
| Small-screen forms and dense tables were awkward | Larger form controls, flexible search width, contained table scrolling and responsive metric layout |
| Login was visually flat | Soft background treatment, responsive card padding and more readable service-unavailable copy |

## Verification

- `npm run build`: passed.
- `npm test`: 19 tests passed. jsdom still prints navigation-not-implemented messages for existing link tests.
- `npm run test:e2e`: 10 tests passed across desktop and mobile Chromium.
- Axe: zero violations on the tested login, populated dashboard and expanded lead intake states.
- Browser checks cover lead submission payload, successful feedback, filter recovery, login, navigation, dialog focus and dismissal, dashboard retry, and document overflow.
- Screenshots are generated in `artifacts/`: dashboard, intake and login for both viewport sizes. This directory is ignored by Git.

## Scope and limits

The local frontend runs at http://127.0.0.1:5173. No backend was listening on port 8000 during the review. Playwright intercepts API requests with deterministic test fixtures; it does not insert real leads, call research providers, or validate database persistence and worker execution. Fixtures are test-only and are not shipped in the application.

The visual and accessibility audit focuses on the shared application shell, login, dashboard and lead intake. Other research detail and administration screens benefit from shared styling but have not received exhaustive flow testing. Mobile uses Chromium emulation, not an actual iPhone or Safari.

To reproduce: install dependencies with `npm ci`, install the browser with `npx playwright install chromium`, then run `npm run test:e2e`. Playwright starts Vite automatically if it is not already running.
