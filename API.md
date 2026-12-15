# API Reference (`/api/v1` & `/mcp`)

All JSON responses follow the standard envelope:
```json
{
  "success": true,
  "data": {},
  "error": null,
  "request_id": "...",
  "meta": {}
}
```

## Authentication & Roles

- Pass Personal Access Token via `Authorization: Bearer <token>` or `X-API-Key: <token>`.
- Roles: `viewer` < `analyst` < `manager` < `admin`, plus `service` (strictly scoped to CRM intake).
- Token scopes narrow the role and are checked on every request: `read` (GET), `write` (other methods, includes `read`), `admin` (admin-only routes, includes all scopes), `mcp:read` (MCP list and read tools), `mcp:write` (`research_company`, includes `mcp:read`). New tokens default to `read` and `write`, so MCP clients need a token created with `mcp:*`. Only an admin using an `admin`-scoped token can create another.
- After a retry, evidence, conflicts, claims, agent runs and triage cover the current run only. Triage returns 404 until that run finishes.

## Endpoints

| Method | Path | Role / Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/v1/health/live` | Public | Liveness probe |
| `GET` | `/api/v1/health/ready` | Public | DB + Redis readiness probe |
| `GET` | `/api/v1/auth/config` | Public | Returns `{demo_mode, demo_username}` (never passwords/hashes) |
| `POST` | `/api/v1/auth/login` | Public (rate-limited) | Demo username/password login (`DEMO_MODE=true`), returns PAT session token |
| `POST` | `/api/v1/auth/logout` | Any PAT | Revokes current session token |
| `GET` | `/api/v1/auth/me` | Any PAT | Current user profile |
| `GET/POST` | `/api/v1/auth/tokens` | Any / Analyst+ | List or mint SHA-256 PAT |
| `POST` | `/api/v1/auth/tokens/{id}/revoke` | Owner / Admin | Revoke PAT |
| `POST` | `/api/v1/leads` | Analyst+ | Create lead & auto-start research (`202`, `409` on duplicate `idempotency_key`) |
| `GET` | `/api/v1/leads` | Viewer+ | List/filter leads (email masked for `viewer`) |
| `PATCH` | `/api/v1/leads/{id}` | Analyst+ | Update lead metadata |
| `POST` | `/api/v1/leads/import` | Analyst+ | Bulk CSV import (`202`) |
| `POST` | `/api/v1/webhooks/leads` | HMAC + Replay | Signs `<X-VE-Timestamp>.<raw request body>` with HMAC-SHA256 and accepts verified intake (`202`) |
| `POST` | `/api/v1/integrations/crm/leads` | `service` / Admin | Authorized CRM intake (`202`) |
| `GET` | `/api/v1/companies` | Viewer+ | List researched companies |
| `GET` | `/api/v1/companies/{id}` | Viewer+ | Full Company Intelligence view |
| `GET` | `/api/v1/companies/{id}/research` | Viewer+ | Research history across runs |
| `DELETE` | `/api/v1/companies/{id}` | Admin | DPDP/GDPR data deletion |
| `GET` | `/api/v1/research/dashboard/stats` | Viewer+ | Dashboard KPIs & distribution |
| `POST` | `/api/v1/research` | Analyst+ | Manual re-research (`202`) |
| `GET` | `/api/v1/research/{id}` | Viewer+ | Job status, agent runs, partial results, scores, triage |
| `GET` | `/api/v1/research/{id}/events` | Viewer+ | SSE progress stream. Authenticate with `Authorization: Bearer` or `X-API-Key`. |
| `POST` | `/api/v1/research/{id}/retry` | Analyst+ | Retry with new `execution_id` |
| `POST` | `/api/v1/research/{id}/cancel` | Analyst+ | Cancel running/queued job |
| `GET` | `/api/v1/research/{id}/evidence` | Viewer+ | Evidence records |
| `GET` | `/api/v1/research/{id}/conflicts` | Viewer+ | Cross-verification conflicts |
| `GET` | `/api/v1/research/{id}/triage` | Viewer+ | Triage decision & rule fired |
| `POST` | `/api/v1/research/{id}/review` | Manager+ | Confirm or override triage with mandatory reason |
| `POST` | `/api/v1/research/{id}/feedback` | Analyst+ | Sales verdict feedback for calibration |
| `GET` | `/api/v1/review-queue` | Viewer+ | Medium/High/Insufficient-data review queue |
| `GET` | `/api/v1/reports/{id}/{json,markdown,pdf}` | Viewer+ | Export report |
| `GET` | `/api/v1/providers` | Viewer+ | Provider config & LLM status |
| `GET` | `/api/v1/providers/health` | Viewer+ | Trigger live provider health probes |
| `GET` | `/api/v1/providers/usage` | Viewer+ | Monthly quota & cache stats |
| `POST` | `/mcp` | PAT | Authenticated JSON-RPC 2.0 MCP server (`research_company`, `get_research_status`, `get_company_report`, `get_evidence`, `list_review_queue`) |

Company and research-job details expose the current structured report under `data.report`. The JSON export returns the same report in `data`. It contains `schema_version`, the company overview, an executive summary, six research sections, cross-verification, scores and triage, source references, and limitations. Markdown, PDF and the MCP report tool render this representation. Completed and partial jobs can be exported. Active jobs show available findings with a pending decision.

Report findings cite short source references such as `S1`. Each entry in `sources` maps its reference to the original evidence IDs. The research evidence endpoint exposes the underlying records, including the evidence excerpt.

The company detail and research status routes accept `include_details=false` for the canonical report and the fields used by the UI. Company details omit the separate snapshot, evidence, and scoring arrays. Research status keeps agent and job metadata and skips raw agent outputs and the duplicate scorecard.
