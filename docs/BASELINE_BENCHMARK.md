# VE – AI Lead Research System: Baseline Performance Benchmark (Phase 1)

**Benchmark Date:** 2026-12-15  
**Baseline Git Head:** `autorepair` (`d15b5db` + uncommitted `Layout.tsx` / `index.css` UI edits)  
**Isolation Guarantee:** Zero production database writes were performed. Live Neon inspection used strictly read-only `SELECT` queries; live external probes used read-only endpoints (`/models`, `/usage`) with zero paid/search credit expenditure. Mocked tests and benchmarks are strictly separated from live integration observations.

> **Correction (2026-12-15):** the Section 3 fixtures lacked the Wikidata `description` field, so every Wikidata lookup raised `KeyError` and that path was never tested. With corrected fixtures the same code (`d15b5db`) scores 11 of 11 on domain discovery, including Zoho. Use `backend/scripts/archetype_benchmark.py` for future comparisons.

---

## 1. Existing Automated Test Suite Results (Baseline)

| Suite | Command | Passed | Failed | Skipped | Duration | Notes |
|---|---|---|---|---|---|---|
| **Backend Pytest** | `.venv\Scripts\python.exe -m pytest -v --tb=short` (`APP_ENV=test`) | **178** | **0** | **27** | 11.70s | All 27 skipped tests are `TEST_DATABASE_URL`-gated Neon integration tests (`TEST_DATABASE_URL` unset in `backend/.env`). |
| **Golden Dataset (Subset)** | `tests/test_golden_dataset.py` | **30** | **0** | **0** | included above | Pure deterministic scoring/triage across 30 synthetic companies. |
| **Frontend Unit (Vitest)** | `npm test` (`vitest run`) | **12** | **0** | **0** | 6.60s | 100% mocked `api.*` in `jsdom` (`app.test.tsx`: 10, `phase11.test.tsx`: 2). |
| **Frontend Prod Build** | `npm run build` (`tsc -b && vite build`) | **PASS** | — | — | 5.89s | Zero TypeScript or Vite bundle errors. |
| **Frontend E2E (Playwright)** | `npx playwright test --reporter=list` | **5** | **7** | **0** | >60s | Mocked API in Chromium; 7 failures on desktop/mobile caused by `d15b5db` nav/heading renames (`Leads Intake` -> `Leads & Research`) and `LoginScreen` label changes (`Fill credentials`). |
| **Worker Runtime Probe** | `python scripts/check_worker_runtime.py` | **PASS** | **0** | **0** | 26s | Python 3.12.9; `celery`, `httpx`, `bs4`, `trafilatura`, `crawl4ai`, `playwright.sync_api` available; Chromium headless launch `PASSED`. |

---

## 2. Existing 100-Company Mocked Benchmark (`tests/test_phase12_benchmark.py`)

Executed via `run_benchmark_suite()` (`APP_ENV=test`, `LLM_PROVIDER=disabled`, `FREE_ONLY_MODE=true`, `ALLOW_PAID_PROVIDERS=false`, mocked agent inputs):

| Metric | Measured Baseline |
|---|---|
| Total cases | **100** |
| Resolved entity identification accuracy | **100.0%** (75 / 75 resolved; 25 abstained separately) |
| Legal registration verification accuracy | **100.0%** |
| Factual claims checked | **380** |
| Citation support accuracy | **100.0%** |
| Invented citations / cross-company contamination / fraud allegations | **0** |
| Risk false positives / false negatives | **0 / 0** |
| VE opportunity relevance | **100.0%** |
| Average research coverage | **67.8 / 100** |
| Paid API cost | **$0.00** |
| Execution duration | **0.295s** |

> **Limitation:** `test_phase12_benchmark.py` bypasses `entity_resolver`, `a1_website`, `a2_legal`, `a3_reputation`, `a4_business`, `a7_financial`, and `a8_regulatory` by constructing pre-populated `WebsiteReport`/`LegalReport`/`BusinessActivityReport` objects directly. It does not measure discovery, crawling, or agent-level bugs.

---

## 3. Representative 11-Archetype End-to-End Pipeline Benchmark (Mocked Providers)

Executed via isolated scratch harness (`baseline_benchmark.py`) running the **actual existing** `entity_resolver`, `A1`–`A8`, `cross_verifier`, `curator`, `claim_verifier`, `scoring`, `triage`, `build_company_report`, and `run_final_fact_check` against `_StubSession` with mocked provider responses (`LLM_PROVIDER=disabled`, `Groq calls = 0`, `Groq tokens = 0`):

| # | Archetype | Input (Name / Domain / Country) | ER Status | Discovered Domain | Expected Domain | Domain OK | Legal Match OK | Ev Total / Unique / Dup | Verified / Unverified Claims | Coverage | Triage | Fact-Check | Time (ms) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Large public (domain) | Microsoft Corp / `microsoft.com` / US | `RESOLVED` | `microsoft.com` | `microsoft.com` | Yes | Yes | 9 / 6 / **3** | 3 / 3 | 100.0 | `LOW` | PASS | 87 |
| 2 | Private company | Stripe, Inc. / `stripe.com` / US | `RESOLVED` | `stripe.com` | `stripe.com` | Yes | Yes | 9 / 6 / **3** | 3 / 4 | 100.0 | `LOW` | PASS | 14 |
| 3 | Indian (name-only) | Tata Consultancy Services / `None` / IN | `RESOLVED` | `tcs.com` | `tcs.com` | Yes | Yes | 7 / 4 / **3** | 3 / 1 | 100.0 | `LOW` | PASS | 11 |
| 4 | International (UK) | Tesco PLC / `tescoplc.com` / GB | `RESOLVED` | `tescoplc.com` | `tescoplc.com` | Yes | Yes | 6 / 4 / **2** | 3 / 2 | 100.0 | `LOW` | PASS | 8 |
| 5 | Small business | BrightSpark Web Studio / `brightsparkstudio.co.uk` / GB | `RESOLVED` | `brightsparkstudio.co.uk` | `brightsparkstudio.co.uk` | Yes | Yes | 5 / 3 / **2** | 3 / 1 | 90.0 | `LOW` | PASS | 7 |
| 6 | Similar names | Apex Solutions / `None` / US | `AMBIGUOUS` | `example.com` *(fallback search)* | `None` | Yes *(A1 no-site)* | Yes | 6 / 3 / **3** | 0 / 1 | 25.0 | `MEDIUM` | PASS | 4 |
| 7 | Limited presence (403) | Stealth Foundry Pvt Ltd / `stealthfoundry.in` / IN | `UNRESOLVED` | `stealthfoundry.in` | `stealthfoundry.in` | Yes | Yes | 2 / 2 / 0 | 1 / 0 | **40.0** | `MEDIUM` | PASS | 3 |
| 8 | Invalid / nonexistent | Nonexistent Fake Corp XYZ 999 / `.invalid` / US | `UNRESOLVED` | `nonexistent-xyz-999.invalid` | `None` | Yes *(unreachable)* | Yes | 1 / 1 / 0 | 0 / 1 | 15.0 | `MEDIUM` | PASS | 3 |
| 9 | Name-only input | Zoho Corporation / `None` / IN | **`UNRESOLVED`** | **`None`** | `zoho.com` | **NO** | Yes | 2 / 1 / **1** | 2 / 0 | 40.0 | `MEDIUM` | PASS | 3 |
| 10 | Domain input | Atlassian / `atlassian.com` / AU | `RESOLVED` | `atlassian.com` | `atlassian.com` | Yes | Yes | 6 / 4 / **2** | 3 / 1 | 100.0 | `LOW` | PASS | 7 |
| 11 | Incorrect domain | Nvidia Corp / `unrelated-bakery.example` / US | `RESOLVED` | `nvidia.com` | `nvidia.com` | Yes | Yes | 5 / 3 / **2** | 3 / 3 | 100.0 | `HIGH` | PASS | 9 |

### Key Observations from the 11-Archetype Mocked Run
- **Official Domain Discovery Accuracy:** **10 / 11 (90.9%)** — `Zoho Corporation` (`IN`, name-only input) had a valid Wikidata P856 (`https://www.zoho.com`) and GLEIF match (`ZOHO CORPORATION PRIVATE LIMITED`), yet `entity_resolver` returned `UNRESOLVED` and `A1_WEBSITE` failed to discover `zoho.com` when search was unavailable (`discovered_domain=None`).
- **Ambiguous Entity Side-Effect (`Apex Solutions`):** Despite `er_status == "AMBIGUOUS"`, `A1_WEBSITE` still queried search and latched onto `example.com` (`apexsolutions-us.example.com`), generating 6 evidence rows for an ambiguous entity.
- **Duplicate Evidence Rate:** **20 / 58 (34.5%)** evidence rows were duplicate URLs created across `ENTITY_RESOLVER`, `A1_WEBSITE`, `A2_LEGAL`, and `A3_REPUTATION`.
- **Inflated Coverage on Restricted Case (`Stealth Foundry`):** Scored `40.0` coverage instead of `25.0` due to the confirmed `scoring.py:599` bug awarding `+15` reputation coverage unconditionally.
- **Individual Agent Timings (CPU-bound mocked I/O):** `ENTITY_RESOLVER` 0–66ms, `A1` 0–1ms, `A2` 0ms, `A3` 0ms, `A4` 0–5ms, `A7` 0–1ms, `A8` 0ms, `A5` 0ms, `A6` 0–1ms.
- **Groq API Calls / Tokens:** **0 calls / 0 tokens** (`LLM_PROVIDER=disabled` in test env).

---

## 4. Live Integration & Historical Database Baseline (Read-Only Observations)

*(Strictly separated from mocked runs; queried read-only from configured Neon branch `ep-crimson-dawn-bd35xj78-pooler.c-8.us-east-2.aws.neon.tech` and live provider endpoints.)*

### 4.1 Live Neon Database Persistence State
- **Stored Entities:** `1` Company (`Tata Consultancy Services`, `tcs.com`), `1` `ResearchJob` (`status="COMPLETED"`, `duration=140.73s`), `65` `Evidence` rows, `133` `Claim` rows.
- **Observed Execution Waste in `agent_runs`:**
  - `A4_BUSINESS`, `A7_FINANCIAL`, `A8_REGULATORY`, `CURATOR`, and `CROSS_VERIFIER` executed **multiple times inside the same execution** due to the `quality_gate` -> `targeted_re_research` loop firing when search was disabled.
  - Pre-retry `AgentRun` rows (`ENTITY_RESOLVER`, `RESEARCH_PLANNER`, `A1`–`A8`, `SCORING`) from prior retries remain mixed in `agent_runs` without execution-attempt filtering.
  - Individual live `AgentRun` latencies observed on `tcs.com`: `ENTITY_RESOLVER` `4,936–19,617ms`, `A1_WEBSITE` `526–15,261ms`, `A2_LEGAL` `1,066–3,922ms`, `A3_REPUTATION` `1,300–14,482ms`, `A4_BUSINESS` `266–298ms` (Groq `"disabled"`), `A5_RISK` `275–284ms` (Groq `"disabled"`), `A6_OPPORTUNITY` `814–1,080ms` (Groq `"disabled"`), `A7_FINANCIAL` `519–5,930ms` (Groq `"disabled"`), `A8_REGULATORY` `1,293–20,784ms` (Groq `"disabled"`), `SCORING` `3,151–3,434ms`.
  - **Groq LLM Calls in Live DB:** **0 calls** — every LLM-capable agent logged `"provider": "disabled"` because `GROQ_FREE_ALLOWANCE_CONFIRMED` is `false` in `backend/.env` and `render.yaml`.

### 4.2 Historical Provider Success & Failure Rates (`provider_usage_logs` in Neon)

| Provider | Live Success | Live Failed | Cache Hits | Live Success Rate |
|---|---|---|---|---|
| `gleif` | 8 | 0 | 51 | **100.0%** |
| `rdap_dns_tls` | 4 | 0 | 7 | **100.0%** |
| `wikidata` | 2 | 0 | 0 | **100.0%** |
| `wikipedia` | 1 | 0 | 0 | **100.0%** |
| `tavily` | 2 | 0 | 0 | **100.0%** *(historical)* |
| `firecrawl` | 8 | 1 | 0 | **88.9%** *(now limit=0)* |
| `duckduckgo` | 5 | 6 | 60 | **45.5%** |
| `gdelt` | 2 | 10 | 17 | **16.7%** |
| `http_crawler` | 4 | 33 | 0 | **10.8%** |
| `sec_edgar` | 0 | 1 | 0 | **0.0%** *(missing User-Agent)* |
| `crawl4ai` | 0 | 4 | 0 | **0.0%** |
| `playwright` | 0 | 4 | 0 | **0.0%** |
| `groq` | 0 | 0 | 0 | **N/A (disabled by config)** |

### 4.3 Live Environment & Read-Only Endpoint Probes (2026-12-15)
- **Groq (`GET /openai/v1/models`):** HTTP **200**, 11 models returned, configured `GROQ_PRIMARY_MODEL=openai/gpt-oss-20b` present. Currently disabled at runtime because `GROQ_FREE_ALLOWANCE_CONFIRMED=False`.
- **Tavily (`GET /usage`):** HTTP **200**, `current_plan="Researcher"`, `plan_usage=9`, `plan_limit=1000`, `paygo_usage=0`, `paygo_limit=null`. *(Confirmed bug: `search.py:275` checks `paygo_limit == 0`, which rejects `paygo_limit=null`.)*
- **Redis / Celery Broker (`127.0.0.1:6379` / configured URL):** `TimeoutError` (not running in local environment).
- **Neon Integration Tests:** 27 tests skipped because `TEST_DATABASE_URL` is not configured in `backend/.env`.
