export const API_BASE = (import.meta.env.VITE_API_BASE || "/api/v1").replace(/\/+$/, "");
const TOKEN_STORAGE_KEY = "ve_pat_token";

export function getAuthToken(): string {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || "";
}

export function setAuthToken(token: string): void {
  if (token.trim()) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token.trim());
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export interface ApiEnvelope<T> {
  success: boolean;
  data: T;
  error: { code: string; message: string; details?: unknown } | null;
  request_id: string;
  meta: Record<string, unknown>;
}

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getAuthToken();
  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  const text = await res.text();
  let parsed: ApiEnvelope<T> | null = null;
  try {
    parsed = text ? (JSON.parse(text) as ApiEnvelope<T>) : null;
  } catch {
    parsed = null;
  }

  if (!res.ok || (parsed && !parsed.success)) {
    const code = parsed?.error?.code || `HTTP_${res.status}`;
    const msg = parsed?.error?.message || res.statusText || "Request failed";
    throw new ApiError(res.status, code, msg);
  }
  if (!parsed) {
    throw new ApiError(res.status, "INVALID_RESPONSE", "Empty or non-JSON API response");
  }
  return parsed.data;
}

export interface UserInfo {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
}

export interface AuthConfig {
  demo_mode: boolean;
  demo_username: string | null;
  app_env?: string;
}

export interface LoginResponse {
  token: string;
  expires_at: string;
  user: UserInfo;
}

export interface LeadItem {
  id: string;
  company_id: string;
  source: string;
  company_name: string;
  website: string | null;
  contact_email?: string | null;
  country: string;
  industry: string | null;
  status: string;
  latest_job_id: string | null;
  latest_job_status: string | null;
  triage_tier: "LOW" | "MEDIUM" | "HIGH" | null;
  triage_action: "PROCEED" | "REVIEW" | "ESCALATE" | null;
  triage_rule: string | null;
  created_at: string;
  updated_at: string;
  /** Present on create: true when an existing lead was matched and no new job was started. */
  deduplicated?: boolean;
}

export interface LeadCreateInput {
  company_name: string;
  website?: string;
  business_email?: string;
  country: string;
  industry?: string;
  notes?: string;
  depth?: "quick" | "standard" | "deep";
}

export interface CsvImportResult {
  total_rows: number;
  created_count: number;
  deduplicated_count: number;
  failed_count: number;
  lead_ids: string[];
  job_ids: string[];
  errors: { row: number; error: string }[];
}

export interface DashboardStats {
  total_leads: number;
  total_companies: number;
  research_completed: number;
  research_completed_only?: number;
  research_partial?: number;
  research_running: number;
  research_queued?: number;
  research_actively_running?: number;
  research_failures: number;
  triage_distribution: { LOW: number; MEDIUM: number; HIGH: number };
  opportunity_overview: { average_opportunity_score: number; high_opportunity_count: number };
  recent_research: {
    job_id: string;
    company_id: string;
    company_name: string;
    domain: string | null;
    country: string;
    status: string;
    current_stage?: string;
    progress_pct: number;
    retry_count?: number;
    error_message?: string | null;
    triage_tier: "LOW" | "MEDIUM" | "HIGH" | null;
    triage_action: string | null;
    risk: number | null;
    opportunity: number | null;
    created_at: string;
    started_at?: string | null;
    completed_at?: string | null;
    updated_at?: string | null;
  }[];
}

export interface HealthReady {
  status?: "healthy" | "degraded" | "unhealthy";
  ready: boolean;
  research_ready: boolean;
  queue_healthy?: boolean;
  database: boolean;
  database_details?: {
    ok: boolean;
    pooled_configured: boolean;
    direct_configured: boolean;
    pool_mode: string;
    ssl_enabled: boolean;
    latency_ms: number | null;
    attempts: number;
    pool: { size: number | null; checked_in: number | null; checked_out: number | null; overflow: number | null } | null;
    error: string | null;
  };
  redis: boolean;
  redis_detail: string;
  broker: { ok: boolean; detail: string };
  result_backend: { ok: boolean; detail: string };
  worker: {
    ok: boolean;
    workers: string[];
    active_tasks: number;
    reserved_tasks: number;
    registered_tasks?: string[];
    required_tasks_registered?: boolean | null;
    detail: string;
  };
  outbox: {
    pending: number;
    failed: number;
    oldest_pending_age_seconds?: number | null;
    last_dispatched_at?: string | null;
    failed_dispatch_attempts?: number;
    waiting_for_worker?: number;
  };
  warnings?: string[];
}

export interface ScoreFactorItem {
  score_name: string;
  factor: string;
  weight: number;
  contribution: number;
  reasoning: string;
  evidence_ids: string[];
  confidence: number;
  missing_info: string | null;
}

export interface ScorecardData {
  identity_confidence: number;
  credibility: number;
  risk: number;
  opportunity: number;
  research_coverage: number;
  rationale: string;
  missing_information: string[];
  factors: ScoreFactorItem[];
}

export interface TriageData {
  tier: "LOW" | "MEDIUM" | "HIGH";
  action: "PROCEED" | "REVIEW" | "ESCALATE";
  insufficient_data: boolean;
  rule_fired: string;
  decided_by: string;
  is_override: boolean;
  override_reason: string | null;
  updated_at: string;
}

export type VerificationStatus = "VERIFIED" | "PARTIALLY_VERIFIED" | "CONFLICTING" | "INFERRED" | "UNKNOWN";

export interface ReportFinding {
  label: string;
  detail: string;
  status: VerificationStatus;
  confidence: number | null;
  references: string[];
  severity: string | null;
}

export interface ReportSource {
  excerpt?: string;
  source_role?: string;
  provider?: string;
  reference: string;
  title: string;
  url: string;
  source_type: string;
  status: VerificationStatus;
  confidence: number;
  retrieved_at: string;
  evidence_ids: string[];
}

export interface CompanyReportData {
  schema_version: 1;
  generated_at: string;
  company: { id: string; name: string; domain: string | null; country: string; industry: string | null };
  job: { id: string; status: string; completed_at: string | null };
  executive_summary: ReportFinding[];
  sections: { key: string; title: string; findings: ReportFinding[] }[];
  verification: ReportFinding[];
  scores: { identity_confidence: number; credibility: number; risk: number | null; opportunity: number | null; research_coverage: number } | null;
  score_factors: ReportFinding[];
  triage: Omit<TriageData, "updated_at" | "decided_by"> | null;
  important_sources: string[];
  sources: ReportSource[];
  financial_intelligence?: {
    metrics?: Record<string, {value: number; currency: string; end?: string; filed?: string}>;
    provider_failure?: string | null;
    disclosure_status?: string;
    revenue_display?: string | null;
    reporting_period?: string | null;
    estimated_company_size_range?: string | null;
    business_maturity?: string;
  } | null;
  regulatory_news_intelligence?: {
    items?: unknown[];
    material_regulatory_actions?: string[];
    unresolved_allegations?: string[];
    resolved_matters?: string[];
    absence_caveat?: string;
  } | null;
  validated_claims?: Record<string, unknown>[];
  research_metadata?: {
    research_date: string;
    duration_seconds: number | null;
    completion_status: string;
    research_outcome?: string;
    provider_failures?: string[];
    providers_used: string[];
    fact_check_passed: boolean;
    fact_check_issues: string[];
    fact_check_retries: number;
  } | null;
  limitations: string[];
  disclaimer: string;
}

export interface AgentRunItem {
  id: string;
  agent: string;
  attempt: number;
  status: string;
  provider: string | null;
  model: string | null;
  latency_ms: number | null;
  tokens_used: number;
  error: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  completed_at: string | null;
}

export interface ResearchJobDetail {
  report?: CompanyReportData | null;
  id: string;
  company_id: string;
  company_name: string;
  company_domain: string | null;
  company_country: string;
  lead_id: string | null;
  status: "QUEUED" | "DISPATCHED" | "RUNNING" | "RETRYING" | "PARTIAL" | "COMPLETED" | "FAILED" | "CANCELLED";
  queue_state?: string;
  depth: string;
  progress_pct: number;
  current_stage: string;
  retry_count: number;
  execution_id: string;
  request_id: string;
  error_message: string | null;
  elapsed_seconds?: number;
  dispatched_at?: string | null;
  lifecycle?: Record<string, any>;
  outbox?: {
    delivery_status: string;
    attempts: number;
    last_error: string | null;
    dispatched_at: string | null;
  } | null;
  partial_results: Record<string, unknown>;
  agent_runs: AgentRunItem[];
  scorecard: ScorecardData | null;
  triage: TriageData | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at?: string;
}

export interface EvidenceItem {
  id: string;
  agent: string;
  title: string;
  summary: string;
  url: string;
  normalized_url?: string;
  source_type: string;
  excerpt: string;
  verification_status: string;
  confidence: number;
  is_primary_source: boolean;
  dedup_group_id?: string | null;
  is_syndicated_duplicate?: boolean;
  entity_relevance_score?: number;
  authority_rank?: number;
  is_stale?: boolean;
  published_at?: string | null;
  retrieved_at: string;
}

export interface ClaimEvidenceLinkItem {
  evidence_id: string;
  relationship_type: string;
  authority_score: number;
  support_score: number;
  rationale: string;
}

export interface ClaimItem {
  id: string;
  company_id: string;
  job_id: string;
  claim_type: string;
  subject: string;
  claim_text: string;
  normalized_value: string | null;
  verification_status: string;
  confidence: number;
  source_agent: string;
  independent_source_count: number;
  validation_notes: string;
  evidence_links: ClaimEvidenceLinkItem[];
  created_at: string;
}

export interface ConflictItem {
  id: string;
  field: string;
  values: { source: string; value: string }[];
  evidence_ids: string[];
  confidence: number;
  severity: string;
  description: string;
}

export interface CompanyIntelligence {
  report?: CompanyReportData | null;
  company: { id: string; name: string; domain: string | null; country: string; industry: string | null };
  job: {
    id: string;
    status: string;
    depth: string;
    progress_pct: number;
    current_stage: string;
    retry_count: number;
    execution_id: string;
    partial_results: Record<string, any>;
    created_at: string;
    completed_at: string | null;
  } | null;
  website_snapshots?: any[];
  registry_records?: any[];
  social_profiles?: any[];
  conflicts?: ConflictItem[];
  risk_flags?: any[];
  scorecard?: ScorecardData | null;
  triage?: TriageData | null;
  evidence?: EvidenceItem[];
}

export interface ReviewQueueItem {
  job_id: string;
  company_id: string;
  company_name: string;
  domain: string | null;
  country: string;
  job_status: string | null;
  tier: "LOW" | "MEDIUM" | "HIGH";
  action: "PROCEED" | "REVIEW" | "ESCALATE";
  insufficient_data: boolean;
  rule_fired: string;
  decided_by: string;
  is_override: boolean;
  override_reason: string | null;
  risk: number | null;
  identity_confidence: number | null;
  research_coverage: number | null;
  updated_at: string;
}

export interface ProviderItem {
  provider: string;
  capability?: string;
  cost_policy?: string;
  free_verified?: boolean;
  docs_url?: string;
  configured: boolean;
  monthly_limit: number;
  monthly_limit_meaning: string;
  monthly_used: number;
  monthly_remaining?: number | null;
  daily_limit?: number;
  daily_used?: number;
  daily_remaining?: number | null;
  per_job_limit?: number;
  cache_hits?: number;
  circuit_state?: "OPEN" | "CLOSED";
  disabled_reason?: string | null;
  fallback_reason?: string | null;
  status: string;
  detail: string;
  latency_ms?: number | null;
  checked_at: string | null;
}

export interface FreePolicySummary {
  free_only_mode: boolean;
  allow_paid_providers: boolean;
  max_paid_api_cost_usd: number;
}

export const TERMINAL_JOB_STATUSES = new Set(["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"]);

export const api = {
  getAuthConfig: () => request<AuthConfig>("/auth/config"),
  login: (username: string, password: string) =>
    request<LoginResponse>("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  logout: () => request<{ logged_out: boolean }>("/auth/logout", { method: "POST", keepalive: true }),
  getMe: () => request<UserInfo>("/auth/me"),
  getHealthReady: () => request<HealthReady>("/health/ready"),
  triggerOutboxRecover: () => request<{ recovered_count: number }>("/research/outbox/recover", { method: "POST" }),
  getDashboardStats: ({ signal }: { signal?: AbortSignal } = {}) =>
    request<DashboardStats>("/research/dashboard/stats", { signal }),
  listLeads: (params?: { q?: string; status?: string; triage_tier?: string }) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.status) qs.set("status", params.status);
    if (params?.triage_tier) qs.set("triage_tier", params.triage_tier);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<LeadItem[]>(`/leads${suffix}`);
  },
  createLead: (body: LeadCreateInput) =>
    request<LeadItem>("/leads", { method: "POST", body: JSON.stringify(body) }),
  deleteLead: (leadId: string) =>
    request<{ deleted: boolean; lead_id: string; company_id: string; company_deleted: boolean; deleted_job_count: number }>(
      `/leads/${leadId}`,
      { method: "DELETE" }
    ),
  importLeadsCsv: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<CsvImportResult>("/leads/import", { method: "POST", body: fd });
  },
  listCompanies: () => request<any[]>("/companies"),
  getCompanyIntelligence: (companyId: string, jobId?: string) =>
    request<CompanyIntelligence>(`/companies/${companyId}?include_details=false${jobId ? `&job_id=${jobId}` : ""}`),
  getCompanyHistory: (companyId: string) => request<any[]>(`/companies/${companyId}/research`),
  startResearch: (companyId: string, depth: "quick" | "standard" | "deep" = "standard") =>
    request<{ job_id: string; status: string }>("/research", {
      method: "POST",
      body: JSON.stringify({ company_id: companyId, depth }),
    }),
  getResearchJob: (jobId: string) => request<ResearchJobDetail>(`/research/${jobId}?include_details=false`),
  getJobEvidence: (
    jobId: string,
    params?: { q?: string; agent?: string; verification_status?: string; exclude_duplicates?: boolean }
  ) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.agent) qs.set("agent", params.agent);
    if (params?.verification_status) qs.set("verification_status", params.verification_status);
    if (params?.exclude_duplicates) qs.set("exclude_duplicates", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<EvidenceItem[]>(`/research/${jobId}/evidence${suffix}`);
  },
  getJobClaims: (jobId: string) => request<ClaimItem[]>(`/research/${jobId}/claims`),
  getJobConflicts: (jobId: string) => request<ConflictItem[]>(`/research/${jobId}/conflicts`),
  retryResearchJob: (jobId: string) =>
    request<{ job_id: string; status: string; retry_count: number }>(`/research/${jobId}/retry`, { method: "POST" }),
  cancelResearchJob: (jobId: string) =>
    request<{ job_id: string; status: string }>(`/research/${jobId}/cancel`, { method: "POST" }),
  getReviewQueue: (params?: { tier?: string; insufficient_data?: boolean; job_status?: string }) => {
    const qs = new URLSearchParams();
    if (params?.tier) qs.set("tier", params.tier);
    if (params?.insufficient_data !== undefined) qs.set("insufficient_data", String(params.insufficient_data));
    if (params?.job_status) qs.set("job_status", params.job_status);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<ReviewQueueItem[]>(`/review-queue${suffix}`);
  },
  reviewTriage: (
    jobId: string,
    body: { decision: "CONFIRM" | "OVERRIDE"; tier?: "LOW" | "MEDIUM" | "HIGH"; action?: "PROCEED" | "REVIEW" | "ESCALATE"; reason: string }
  ) => request(`/research/${jobId}/review`, { method: "POST", body: JSON.stringify(body) }),
  submitFeedback: (jobId: string, body: { verdict_correct: boolean; reason: string }) =>
    request(`/research/${jobId}/feedback`, { method: "POST", body: JSON.stringify(body) }),
  getJsonReport: (jobId: string) => request<CompanyReportData>(`/reports/${jobId}/json`),
  downloadReportBlob: async (jobId: string, fmt: "markdown" | "pdf") => {
    const token = getAuthToken();
    const res = await fetch(`${API_BASE}/reports/${jobId}/${fmt}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP_${res.status}`, "Failed to download report");
    return res.blob();
  },
  getProviders: () => request<{ providers: ProviderItem[]; llm: Record<string, any>; policy?: FreePolicySummary }>("/providers"),
  probeProvidersHealth: () => request<{ providers: ProviderItem[]; llm: Record<string, any>; policy?: FreePolicySummary }>("/providers/health"),
  getProvidersUsage: () =>
    request<{
      month: string;
      usage: {
        provider: string;
        month: string;
        total_calls: number;
        live_calls?: number;
        cache_hits?: number;
        billable_units: number;
        monthly_limit: number;
        monthly_remaining?: number | null;
      }[];
      cache: { total_entries: number; active_entries: number; total_hits_month?: number };
      llm: Record<string, any>;
      policy?: FreePolicySummary;
    }>("/providers/usage"),
};
