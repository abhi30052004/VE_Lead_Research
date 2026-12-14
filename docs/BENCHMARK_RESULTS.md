# VE AI Lead Research — Benchmark, Security & QA Results (Phase 12)

**Run Date:** 2026-12-14  
**Environment:** Offline / Mocked-Provider Deterministic Benchmark (`APP_ENV=test`, `LLM_PROVIDER=disabled`, `FREE_ONLY_MODE=true`, `ALLOW_PAID_PROVIDERS=false`)

---

## 1. 100-Company Benchmark Measurements

Evaluated across 100 controlled cases spanning:
- **25** established public companies
- **20** private SMEs
- **15** startups (including free-mail and recent-domain cases)
- **15** similarly named / ambiguous entities
- **15** inactive / dissolved / parked / regulatory-warned entities
- **10** limited-public-info / restricted-access entities

| Metric | Target | Measured Result |
|---|---|---|
| Total benchmark cases | >= 100 | **100** |
| Resolved entity identification accuracy | >= 98% | **100.0%** (75 / 75 resolved) |
| Unresolved / abstained identity cases (reported separately) | Separate | **25** (15 ambiguous + 10 limited info) |
| Legal registration verification accuracy | High | **100.0%** |
| Factual claims checked | — | **380** |
| Citation support accuracy | 100% | **100.0%** |
| Invented registration numbers, financials, or citations | 0 | **0** |
| Cross-company evidence contamination | 0 | **0** |
| Unsupported fraud allegations | 0 | **0** |
| Risk false positives (`LOW` -> `HIGH`) | 0 | **0** |
| Risk false negatives (`HIGH` -> non-`HIGH`) | 0 | **0** |
| VE opportunity recommendation relevance | High | **100.0%** |
| Average research coverage | — | **67.8 / 100** |
| Paid API expenditure | $0.00 | **$0.00** (`free_only_mode=true`, `allow_paid_providers=false`) |
| Benchmark execution duration | — | **0.146s** |

---

## 2. Infrastructure Failure & Security Validation

All scenarios in `tests/test_phase12_security_and_failures.py` and `tests/test_phase8_orchestration.py` passed:
- **Infrastructure resilience:** Neon disconnection (`OperationalError`), Redis/queue degradation, Celery worker restart (`allow_running_retry=True`), duplicate job delivery (`SKIPPED`), cancellation (`CANCELLED`), search quota exhaustion (`SearchUnavailable`), LLM disabled/quota fallback, website timeout, HTTP 403/429 & CAPTCHA restrictions, and missing/uncovered registries (`NOT_COVERED` / `REGISTRY_UNAVAILABLE`).
- **Security controls:** SSRF & DNS rebinding protection (`validate_url_ssrf`), malicious redirect blocking (`fetch_page`), browser URL restrictions (`validate_browser_request_url`), prompt-injection sanitization & `<untrusted_data>` wrapping, secret masking (`mask_secrets`), PII stripping (`filter_private_lead_data`), unauthorized API rejection (`401`), RBAC enforcement (`role_satisfies`), webhook HMAC/replay rejection, CSV formula neutralization, stored XSS stripping, legal-safe language enforcement, and zero local SQLite/DB files created.

---

## 3. Full Test Suite Results

- **Backend (`pytest -q`):** **117 passed, 25 skipped, 0 failed** (`5.46s`).
  - The 25 skipped tests are environment-gated live Neon PostgreSQL / live-provider integration checks that automatically skip when `TEST_DATABASE_URL` or live network access is not configured in the test environment.
- **Frontend (`npm test`):** **19 passed, 0 failed** across `app.test.tsx` and `phase11.test.tsx`.
- **Frontend Production Build (`npm run build`):** `tsc -b && vite build` succeeded.

---

## 4. Known Limitations

1. **Mocked vs. Live Providers:** The 100-company benchmark uses deterministic mocked providers for repeatability; live external provider accuracy depends on target site availability, rate limits, and third-party registry uptime.
2. **Live Neon / Redis Integration Tests:** The 25 skipped backend tests require an isolated Neon test branch (`TEST_DATABASE_URL`) and running Redis instance; run `alembic upgrade head` against your Neon database before executing live integration tests.
3. **Provisional Thresholds:** Scoring and triage numeric thresholds (`scoring.py`, `triage.py`, rule version `2026.12.phase9`) are provisional heuristics and should not be interpreted as calibrated probabilities.

---

## 5. Reproducible Commands

```powershell
# Backend full unit, benchmark, security & orchestration suite
cd VE_Lead_Research\backend
$env:APP_ENV="test"
pytest -q

# 100-company benchmark metrics JSON
$env:APP_ENV="test"; $env:LLM_PROVIDER="disabled"
python -c "import json; from tests.test_phase12_benchmark import run_benchmark_suite; print(json.dumps(run_benchmark_suite(), indent=2))"

# Frontend tests & production build
cd ..\frontend
npm test
npm run build
```
