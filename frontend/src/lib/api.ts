export const API_BASE = (import.meta.env.VITE_API_BASE || "/api/v1").replace(/\/+$/, "");

let patToken = "";
let csrfToken = "";
let refreshPromise: Promise<LoginResponse | null> | null = null;

export interface AuthCallbacks {
  onSessionRefreshed?: (session: LoginResponse) => void;
  onAuthExpired?: (reason?: string) => void;
}

let authCallbacks: AuthCallbacks = {};

export function setAuthCallbacks(callbacks: AuthCallbacks): void {
  authCallbacks = callbacks;
}

export function getAuthToken(): string {
  return patToken;
}

export function setAuthToken(token: string): void {
  patToken = token.trim();
}

export function getCsrfToken(): string {
  return csrfToken;
}

export function setCsrfToken(token: string): void {
  csrfToken = token.trim();
}

export function clearAuthState(): void {
  patToken = "";
  csrfToken = "";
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

const AUTH_LIFECYCLE_PATHS = new Set([
  "/auth/login",
  "/auth/register",
  "/auth/verify-email",
  "/auth/resend-verification",
  "/auth/forgot-password",
  "/auth/reset-password",
  "/auth/refresh",
  "/auth/logout",
]);

const REFRESH_LOCK_NAME = "ve_auth_refresh";
const REFRESH_SYNC_KEY = "ve_auth_last_refresh";
const authChannel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("ve_auth_sync") : null;
let lastCrossTabRefreshAt = 0;

if (authChannel) {
  authChannel.onmessage = (event: MessageEvent<{ type?: string; csrf_token?: string; refreshedAt?: number }>) => {
    if (event.data?.type === "REFRESHED") {
      if (event.data.csrf_token) setCsrfToken(event.data.csrf_token);
      if (event.data.refreshedAt) lastCrossTabRefreshAt = Math.max(lastCrossTabRefreshAt, event.data.refreshedAt);
    } else if (event.data?.type === "EXPIRED") {
      clearAuthState();
    }
  };
}

async function withCrossTabRefreshLock<T>(fn: () => Promise<T>): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks?.request) {
    return navigator.locks.request(REFRESH_LOCK_NAME, fn);
  }
  return fn();
}

function readCrossTabRefreshTimestamp(): number {
  try {
    const raw = typeof localStorage !== "undefined" ? localStorage.getItem(REFRESH_SYNC_KEY) : null;
    const parsed = raw ? Number(raw) : 0;
    return Number.isFinite(parsed) ? Math.max(lastCrossTabRefreshAt, parsed) : lastCrossTabRefreshAt;
  } catch {
    return lastCrossTabRefreshAt;
  }
}

export async function refreshAuthSession(): Promise<LoginResponse | null> {
  if (refreshPromise) {
    return refreshPromise;
  }
  const startedAt = Date.now();
  refreshPromise = withCrossTabRefreshLock(async () => {
    try {
      // Another tab may have rotated the shared refresh cookie while we waited on the lock.
      if (readCrossTabRefreshTimestamp() > startedAt - 2000) {
        const meRes = await fetch(`${API_BASE}/auth/me`, {
          method: "GET",
          headers: { "X-Requested-With": "XMLHttpRequest" },
          credentials: "include",
        });
        if (meRes.ok) {
          const meJson = (await meRes.json()) as ApiEnvelope<UserInfo>;
          if (meJson?.success && meJson.data) {
            if (meJson.data.csrf_token) setCsrfToken(meJson.data.csrf_token);
            const synced: LoginResponse = {
              expires_at: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
              csrf_token: meJson.data.csrf_token || csrfToken,
              user: meJson.data,
            };
            authCallbacks.onSessionRefreshed?.(synced);
            return synced;
          }
        }
      }

      const headers = new Headers({
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
      });
      if (csrfToken) {
        headers.set("X-CSRF-Token", csrfToken);
      }
      const res = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers,
        body: "{}",
        credentials: "include",
      });
      const text = await res.text();
      let parsed: ApiEnvelope<LoginResponse> | null = null;
      try {
        parsed = text ? (JSON.parse(text) as ApiEnvelope<LoginResponse>) : null;
      } catch {
        parsed = null;
      }
      if (!res.ok || !parsed?.success || !parsed.data) {
        setCsrfToken("");
        authChannel?.postMessage({ type: "EXPIRED" });
        return null;
      }
      if (parsed.data.csrf_token) {
        setCsrfToken(parsed.data.csrf_token);
      }
      const now = Date.now();
      lastCrossTabRefreshAt = now;
      try {
        localStorage?.setItem(REFRESH_SYNC_KEY, String(now));
      } catch {
        // Ignore storage errors in restricted contexts.
      }
      authChannel?.postMessage({ type: "REFRESHED", csrf_token: parsed.data.csrf_token, refreshedAt: now });
      authCallbacks.onSessionRefreshed?.(parsed.data);
      return parsed.data;
    } catch {
      return null;
    } finally {
      refreshPromise = null;
    }
  });
  return refreshPromise;
}

async function refreshCsrfFromSession(): Promise<string> {
  try {
    const me = await request<UserInfo>("/auth/me");
    if (me?.csrf_token) {
      setCsrfToken(me.csrf_token);
    }
    return csrfToken;
  } catch {
    return "";
  }
}

interface RequestRetryState {
  csrfRetried: boolean;
  authRetried: boolean;
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  retryState: RequestRetryState = { csrfRetried: false, authRetried: false }
): Promise<T> {
  const token = getAuthToken();
  const method = (init.method || "GET").toUpperCase();
  const isMutation = !["GET", "HEAD", "OPTIONS"].includes(method);
  const isAuthLifecycle = AUTH_LIFECYCLE_PATHS.has(path);
  const skipCsrfHydrate = isAuthLifecycle || path === "/auth/me";
  if (!token && isMutation && !skipCsrfHydrate && !csrfToken) {
    await refreshCsrfFromSession();
  }

  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  } else if (csrfToken && isMutation) {
    headers.set("X-CSRF-Token", csrfToken);
  }
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers, credentials: "include" });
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

    if (res.status === 401 && !token && !isAuthLifecycle && !retryState.authRetried) {
      const refreshed = await refreshAuthSession();
      if (refreshed) {
        return request<T>(path, init, { ...retryState, authRetried: true });
      }
      if (path !== "/auth/me") {
        authCallbacks.onAuthExpired?.("Your session has expired. Please sign in again.");
      }
    }

    if (
      res.status === 403 &&
      !retryState.csrfRetried &&
      !token &&
      isMutation &&
      !skipCsrfHydrate &&
      msg.toLowerCase().includes("csrf")
    ) {
      setCsrfToken("");
      const refreshedCsrf = await refreshCsrfFromSession();
      if (refreshedCsrf) {
        return request<T>(path, init, { ...retryState, csrfRetried: true });
      }
    }
    throw new ApiError(res.status, code, msg);
  }
  if (!parsed) {
    throw new ApiError(res.status, "INVALID_RESPONSE", "Empty or non-JSON API response");
  }
  return parsed.data;
}

export interface UserInfo {
  id: string;
  username?: string | null;
  email: string;
  pending_email?: string | null;
  full_name: string;
  role: string;
  is_active: boolean;
  is_email_verified?: boolean;
  created_at?: string | null;
  last_login_at?: string | null;
  csrf_token?: string;
}

export interface LoginResponse {
  expires_at: string;
  refresh_expires_at?: string | null;
  remember_me?: boolean;
  user: UserInfo;
  csrf_token: string;
}

export interface RegisterResponse {
  user: UserInfo;
  email_delivery_configured: boolean;
  verification_email_sent: boolean;
  configuration_required: string | null;
  message: string;
}

export interface AdminUserItem {
  id: string;
  username: string | null;
  email: string;
  pending_email: string | null;
  full_name: string;
  role: string;
  is_active: boolean;
  is_email_verified: boolean;
  email_verified_at: string | null;
  created_at: string;
  last_login_at: string | null;
  total_leads: number;
  total_research_jobs: number;
  active_sessions: number;
  is_protected_admin: boolean;
}

export interface AuditLogItem {
  id: string;
  user_id: string | null;
  actor: string;
  action: string;
  target_type: string;
  target_id: string;
  detail: Record<string, unknown>;
  request_id: string;
  created_at: string;
}

export interface AdminSettingsData {
  app_name: string;
  app_env: string;
  access_token_ttl_minutes: number;
  refresh_token_ttl_days: number;
  session_ttl_hours: number;
  email_delivery_configured: boolean;
  email_verification_enforced: boolean;
  smtp_host: string | null;
  smtp_port: number;
  smtp_from_email: string | null;
  frontend_base_url: string;
  cors_allowed_origins: string[];
  trusted_hosts: string[];
  rate_limits: Record<string, number>;
  free_only_mode: boolean;
  allow_paid_providers: boolean;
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
  country?: string;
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
  category?: string;
  collection_method?: string;
  published_at?: string | null;
  reference: string;
  title: string;
  url: string;
  source_type: string;
  status: VerificationStatus;
  confidence: number;
  retrieved_at: string;
  evidence_ids: string[];
  direct_link?: boolean;
  record_id?: string | null;
}

export interface SourceActivity {
  discovery_status?: string | null;
  profiles?: {
    url: string;
    platform: string;
    about_summary?: string | null;
    latest_post?: string | null;
    sections: { section: string; status: string; direct_status: string; reason?: string | null }[];
    collected: { section: string; text: string; url: string; method: string; retrieved_at: string; published_at?: string | null; evidence_id: string }[];
  }[];
  source: string;
  category: string;
  status: "SUCCESS" | "PARTIAL" | "RESTRICTED" | "NOT_FOUND" | "NOT_CONFIGURED" | "DISABLED" | "QUOTA_EXCEEDED" | "FAILED" | "LINK_ONLY";
  attempts: number;
  succeeded: number;
  from_cache: number;
  reason: string | null;
  key?: string;
  method?: string;
  references?: string[];
}

export interface PublicCompanySignalItem {
  source: string;
  organization: string;
  repository: string;
  description?: string | null;
  url: string;
  last_pushed_at?: string | null;
  match_reason?: string;
  references: string[];
}

export interface PublicCompanySignals {
  status: "COLLECTED" | "EMPTY" | "UNAVAILABLE" | "NOT_ATTEMPTED";
  organization?: string | null;
  organization_url?: string | null;
  reason?: string | null;
  items: PublicCompanySignalItem[];
}

export interface CompanyReportData {
  intelligence_sections?: { key: string; title: string; findings: ReportFinding[] }[];
  unavailable_sections?: { key: string; title: string; reason: string }[];
  source_activity?: SourceActivity[];
  public_company_signals?: PublicCompanySignals | null;
  source_summary?: {
    attempted: number;
    successful: number;
    partial: number;
    restricted: number;
    failed: number;
    not_found: number;
    verified_evidence: number;
  } | null;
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
    evidence_ids?: string[];
  } | null;
  regulatory_news_intelligence?: {
    items?: { category: string; evidence_id?: string | null }[];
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

export const TERMINAL_JOB_STATUSES = new Set(["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"]);

export const api = {
  login: (username: string, password: string, rememberMe?: boolean) =>
    request<LoginResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify(rememberMe ? { username, password, remember_me: true } : { username, password }),
    }),
  register: (body: { full_name: string; email: string; password: string; confirm_password: string }) =>
    request<RegisterResponse>("/auth/register", { method: "POST", body: JSON.stringify(body) }),
  verifyEmail: (token: string) =>
    request<{ verified: boolean; email: string; purpose: string }>("/auth/verify-email", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  resendVerification: (email: string) =>
    request<{ email_delivery_configured: boolean; sent: boolean; message: string }>("/auth/resend-verification", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  forgotPassword: (email: string) =>
    request<{ email_delivery_configured: boolean; sent: boolean; message: string }>("/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  resetPassword: (body: { token: string; new_password: string; confirm_password: string }) =>
    request<{ reset: boolean; revoked_sessions: number }>("/auth/reset-password", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateProfile: (body: { full_name?: string; email?: string }) =>
    request<{
      user: UserInfo;
      email_change_pending: boolean;
      email_delivery_configured: boolean;
      verification_email_sent: boolean;
      message: string;
    }>("/auth/profile", { method: "PATCH", body: JSON.stringify(body) }),
  changePassword: (body: { current_password: string; new_password: string; confirm_password: string }) =>
    request<{ changed: boolean; revoked_sessions: number }>("/auth/change-password", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  refresh: () => refreshAuthSession(),
  logout: () => request<{ logged_out: boolean }>("/auth/logout", { method: "POST", keepalive: true }),
  listUsers: ({ signal }: { signal?: AbortSignal } = {}) => request<AdminUserItem[]>("/admin/users", { signal }),
  activateUser: (userId: string) =>
    request<{ id: string; is_active: boolean }>(`/admin/users/${userId}/activate`, { method: "POST" }),
  deactivateUser: (userId: string) =>
    request<{ id: string; is_active: boolean; revoked_sessions: number }>(`/admin/users/${userId}/deactivate`, {
      method: "POST",
    }),
  verifyUserEmail: (userId: string) =>
    request<{ id: string; is_email_verified: boolean }>(`/admin/users/${userId}/verify-email`, { method: "POST" }),
  revokeUserSessions: (userId: string) =>
    request<{ id: string; revoked_sessions: number }>(`/admin/users/${userId}/revoke-sessions`, { method: "POST" }),
  deleteUser: (userId: string) =>
    request<{ deleted: boolean; id: string }>(`/admin/users/${userId}`, { method: "DELETE" }),
  listAuditLogs: (action?: string, { signal }: { signal?: AbortSignal } = {}) =>
    request<AuditLogItem[]>(`/admin/audit-logs${action ? `?action=${encodeURIComponent(action)}` : ""}`, { signal }),
  getAdminSettings: ({ signal }: { signal?: AbortSignal } = {}) =>
    request<AdminSettingsData>("/admin/settings", { signal }),
  listProviders: ({ signal }: { signal?: AbortSignal } = {}) =>
    request<{ providers: Record<string, any>[]; llm: Record<string, any>; policy: Record<string, any> }>("/providers", { signal }),
  getResearchCapabilities: ({ signal }: { signal?: AbortSignal } = {}) =>
    request<{
      website_discovery: { available: boolean; providers: string[] };
      web_search: { available: boolean; providers: string[] };
      news: { available: boolean; providers: string[] };
      registries: { available: boolean; providers: string[] };
      synthesis: { available: boolean; providers: string[] };
      expected_limitations: string[];
    }>("/research/capabilities", { signal }),
  getMe: async ({ signal }: { signal?: AbortSignal } = {}) => {
    const me = await request<UserInfo>("/auth/me", { signal });
    if (me?.csrf_token) setCsrfToken(me.csrf_token);
    return me;
  },
  getHealthReady: ({ signal }: { signal?: AbortSignal } = {}) => request<HealthReady>("/health/ready", { signal }),
  getDashboardStats: ({ signal }: { signal?: AbortSignal } = {}) =>
    request<DashboardStats>("/research/dashboard/stats", { signal }),
  listLeads: (
    params?: { q?: string; status?: string; triage_tier?: string; research?: "active" | "finished" | "failed"; limit?: number; offset?: number },
    options?: { signal?: AbortSignal }
  ) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.status) qs.set("status", params.status);
    if (params?.triage_tier) qs.set("triage_tier", params.triage_tier);
    if (params?.research) qs.set("research", params.research);
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    if (params?.offset !== undefined) qs.set("offset", String(params.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<LeadItem[]>(`/leads${suffix}`, { signal: options?.signal });
  },
  createLead: (body: LeadCreateInput) =>
    request<LeadItem>("/leads", { method: "POST", body: JSON.stringify(body) }),
  deleteLead: (leadId: string) =>
    request<{ deleted: boolean; lead_id: string; company_id: string; company_deleted: boolean; deleted_job_count: number }>(
      `/leads/${leadId}`,
      { method: "DELETE" }
    ),
  deleteAllLeads: () =>
    request<{ deleted: boolean; deleted_lead_count: number; deleted_job_count: number; deleted_company_count: number }>(
      "/leads",
      { method: "DELETE" }
    ),
  importLeadsCsv: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<CsvImportResult>("/leads/import", { method: "POST", body: fd });
  },
  listCompanies: ({ signal }: { signal?: AbortSignal } = {}) => request<any[]>("/companies", { signal }),
  getCompanyIntelligence: (companyId: string, jobId?: string, options?: { signal?: AbortSignal }) =>
    request<CompanyIntelligence>(`/companies/${companyId}?include_details=false${jobId ? `&job_id=${jobId}` : ""}`, {
      signal: options?.signal,
    }),
  getCompanyHistory: (companyId: string, options?: { signal?: AbortSignal }) =>
    request<any[]>(`/companies/${companyId}/research`, { signal: options?.signal }),
  startResearch: (companyId: string, depth: "quick" | "standard" | "deep" = "standard") =>
    request<{ job_id: string; status: string }>("/research", {
      method: "POST",
      body: JSON.stringify({ company_id: companyId, depth }),
    }),
  /** includeReport: false is much faster; the report is then left out until research ends. */
  getResearchJob: (jobId: string, options?: { signal?: AbortSignal; includeReport?: boolean }) =>
    request<ResearchJobDetail>(
      `/research/${jobId}?include_details=false${options?.includeReport === false ? "&include_report=false" : ""}`,
      { signal: options?.signal }
    ),
  getJobEvidence: (
    jobId: string,
    params?: { q?: string; agent?: string; verification_status?: string; exclude_duplicates?: boolean },
    options?: { signal?: AbortSignal }
  ) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.agent) qs.set("agent", params.agent);
    if (params?.verification_status) qs.set("verification_status", params.verification_status);
    if (params?.exclude_duplicates) qs.set("exclude_duplicates", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<EvidenceItem[]>(`/research/${jobId}/evidence${suffix}`, { signal: options?.signal });
  },
  getJobClaims: (jobId: string, options?: { signal?: AbortSignal }) =>
    request<ClaimItem[]>(`/research/${jobId}/claims`, { signal: options?.signal }),
  getJobConflicts: (jobId: string, options?: { signal?: AbortSignal }) =>
    request<ConflictItem[]>(`/research/${jobId}/conflicts`, { signal: options?.signal }),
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
  getJsonReport: (jobId: string, options?: { signal?: AbortSignal }) =>
    request<CompanyReportData>(`/reports/${jobId}/json`, { signal: options?.signal }),
  downloadReportBlob: async (jobId: string, fmt: "markdown" | "pdf" | "docx", _authRetried = false): Promise<Blob> => {
    const token = getAuthToken();
    const res = await fetch(`${API_BASE}/reports/${jobId}/${fmt}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      credentials: "include",
    });
    if (res.status === 401 && !token && !_authRetried) {
      const refreshed = await refreshAuthSession();
      if (refreshed) {
        return api.downloadReportBlob(jobId, fmt, true);
      }
      authCallbacks.onAuthExpired?.("Your session has expired. Please sign in again.");
    }
    if (!res.ok) throw new ApiError(res.status, `HTTP_${res.status}`, "Failed to download report");
    return res.blob();
  },
};
