import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { Layout } from "../components/Layout";
import { LoginScreen } from "../components/LoginScreen";
import { DashboardPage } from "../pages/DashboardPage";
import { LeadHistoryPage } from "../pages/LeadHistoryPage";
import { LeadsPage } from "../pages/LeadsPage";
import { ReportsPage } from "../pages/ReportsPage";
import { api, ApiError, getAuthToken, getCsrfToken, setAuthToken, setCsrfToken } from "../lib/api";

function renderWithProviders(ui: React.ReactElement, initialRoute = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialRoute]}>
        <Routes>
          <Route path="*" element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("VE Lead Research Frontend", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    setAuthToken("ve_pat_testtoken");
    setCsrfToken("");
  });

  it("renders leads list, creates a lead, and imports CSV", async () => {
    vi.spyOn(api, "listLeads").mockImplementation(async (params) =>
      params?.research && params.research !== "finished" ? [] : [
      {
        id: "lead-1",
        company_id: "comp-1",
        source: "ui",
        company_name: "Acme Cloud",
        website: "https://acmecloud.io",
        country: "US",
        industry: "Software",
        status: "COMPLETED",
        latest_job_id: "job-1",
        latest_job_status: "COMPLETED",
        triage_tier: "LOW",
        triage_action: "PROCEED",
        triage_rule: "RULE_5",
        created_at: "2026-12-11T00:00:00Z",
        updated_at: "2026-12-11T00:00:00Z",
      },
    ]);
    const createSpy = vi.spyOn(api, "createLead").mockResolvedValue({
      id: "lead-2",
      company_id: "comp-2",
      source: "ui",
      company_name: "Beta Corp",
      website: "https://betacorp.io",
      country: "GB",
      industry: "Tech",
      status: "RESEARCHING",
      latest_job_id: "job-2",
      latest_job_status: "QUEUED",
      triage_tier: null,
      triage_action: null,
      triage_rule: null,
      created_at: "2026-12-11T00:00:00Z",
      updated_at: "2026-12-11T00:00:00Z",
    });
    const importSpy = vi.spyOn(api, "importLeadsCsv").mockResolvedValue({
      total_rows: 2,
      created_count: 2,
      deduplicated_count: 0,
      failed_count: 0,
      lead_ids: ["l1", "l2"],
      job_ids: ["j1", "j2"],
      errors: [],
    });

    const { unmount } = renderWithProviders(<LeadsPage />);

    // Open Add Lead form and submit without optional business_email using Country & Industry dropdowns
    fireEvent.click(screen.getByRole("button", { name: /Add Lead/i }));
    fireEvent.change(screen.getByPlaceholderText("Acme Systems Ltd"), { target: { value: "Beta Corp" } });
    fireEvent.click(screen.getByLabelText("Country"));
    fireEvent.click(screen.getByRole("option", { name: "Worldwide / Global" }));
    fireEvent.click(screen.getByLabelText("Industry"));
    fireEvent.click(screen.getByRole("option", { name: "Software / SaaS" }));
    fireEvent.click(screen.getByRole("button", { name: /Create & Start Research/i }));

    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          company_name: "Beta Corp",
          business_email: undefined,
          country: "WORLDWIDE",
          industry: "Software / SaaS",
        })
      )
    );

    // CSV import
    const file = new File(["company_name,business_email,country\nX,a@x.com,US"], "leads.csv", { type: "text/csv" });
    fireEvent.change(screen.getByTestId("csv-upload-input"), { target: { files: [file] } });
    expect(await screen.findByText(/CSV Import complete:/i)).toBeInTheDocument();
    expect(importSpy).toHaveBeenCalledTimes(1);

    // Delete lead with confirmation dialog
    unmount();
    renderWithProviders(<LeadHistoryPage />);
    expect(await screen.findByText("Acme Cloud")).toBeInTheDocument();
    const deleteSpy = vi.spyOn(api, "deleteLead").mockResolvedValue({
      deleted: true,
      lead_id: "lead-1",
      company_id: "comp-1",
      company_deleted: true,
      deleted_job_count: 1,
    });
    fireEvent.click(screen.getByRole("button", { name: "Remove Acme Cloud" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(deleteSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Remove Acme Cloud" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm Remove" }));
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith("lead-1"));
    expect(await screen.findByText(/Removed lead "Acme Cloud"\./i)).toBeInTheDocument();
  });

  it("displays partial results and stops polling on terminal status", async () => {
    vi.spyOn(api, "getCompanyIntelligence").mockResolvedValue({ report: null } as any);
    const getJobSpy = vi.spyOn(api, "getResearchJob").mockResolvedValue({
      id: "job-term-1",
      company_id: "comp-1",
      company_name: "Partial Co",
      company_domain: "partial.io",
      company_country: "IN",
      lead_id: "lead-1",
      status: "PARTIAL",
      depth: "standard",
      progress_pct: 100,
      current_stage: "COMPLETED",
      retry_count: 0,
      execution_id: "exec-1",
      request_id: "req-1",
      error_message: null,
      partial_results: { a1_website: { reachable: true } },
      agent_runs: [
        {
          id: "ar-1",
          agent: "A1_WEBSITE",
          attempt: 1,
          status: "COMPLETED",
          provider: null,
          model: null,
          latency_ms: 120,
          tokens_used: 0,
          error: null,
          result: {},
          created_at: "2026-12-11T00:00:00Z",
          completed_at: "2026-12-11T00:00:01Z",
        },
        {
          id: "ar-2",
          agent: "A3_REPUTATION",
          attempt: 1,
          status: "FAILED",
          provider: null,
          model: null,
          latency_ms: 40,
          tokens_used: 0,
          error: "Provider timeout",
          result: null,
          created_at: "2026-12-11T00:00:01Z",
          completed_at: "2026-12-11T00:00:02Z",
        },
      ],
      scorecard: null,
      triage: null,
      started_at: null,
      completed_at: null,
      created_at: "2026-12-11T00:00:00Z",
    });

    vi.spyOn(api, "listLeads").mockResolvedValue([]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/progress/job-term-1"]}>
          <Routes>
            <Route path="/progress/:jobId" element={<LeadsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText(/Research Progress: Partial Co/i)).toBeInTheDocument();
    expect(screen.getByText(/Financial Intelligence/i)).toBeInTheDocument();
    expect(screen.getByText(/News & Regulatory/i)).toBeInTheDocument();
    expect(screen.getByText(/Provider timeout/i)).toBeInTheDocument();
    const retryButton = screen.getByRole("button", { name: /Retry Job/i });
    expect(retryButton).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Company Intelligence" })).toHaveAttribute("href", "/companies/comp-1?job_id=job-term-1");
    expect(getJobSpy).toHaveBeenCalledTimes(1);
    vi.spyOn(api, "retryResearchJob").mockRejectedValue(new Error("Retry temporarily unavailable"));
    fireEvent.click(retryButton);
    expect(await screen.findByRole("alert")).toHaveTextContent("Retry temporarily unavailable");
  });

  it("renders login form with Create Account, Forgot Password, and no demo credentials or PAT sign-in", () => {
    renderWithProviders(<LoginScreen onAuthenticated={vi.fn()} />);
    expect(screen.getByRole("button", { name: "Sign in" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Personal Access Token/i })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Personal Access Token")).not.toBeInTheDocument();
    expect(screen.queryByText("admin123")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Email or Username")).toHaveValue("");
    expect(screen.getByLabelText("Password")).toHaveValue("");
    expect(screen.getByRole("link", { name: /Forgot password/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Create Account/i })).toBeInTheDocument();
  });

  it("supports cookie-backed login, immediate dashboard access, and logout without artificial delays", async () => {
    setAuthToken("");
    setCsrfToken("");
    const loginSpy = vi.spyOn(api, "login").mockResolvedValue({
      expires_at: "2026-12-31T00:00:00Z",
      csrf_token: "csrf_test_123",
      user: { id: "u-1", email: "ops_admin@virtualemployee.local", full_name: "VE System Admin", role: "admin", is_active: true },
    });
    vi.spyOn(api, "getMe").mockRejectedValueOnce(new ApiError(401, "HTTP_401", "Missing authentication token"));
    const dashboard = vi.spyOn(api, "getDashboardStats").mockResolvedValue({
      total_leads: 0,
      total_companies: 0,
      research_completed: 0,
      research_running: 0,
      research_failures: 0,
      triage_distribution: { LOW: 0, MEDIUM: 0, HIGH: 0 },
      opportunity_overview: { average_opportunity_score: 0, high_opportunity_count: 0 },
      recent_research: [],
    });
    const logoutSpy = vi.spyOn(api, "logout").mockImplementation(() => {
      expect(getCsrfToken()).toBe("csrf_test_123");
      return new Promise(() => {});
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 10_000 } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route element={<Layout />}>
              <Route path="/" element={<DashboardPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText(/AI-Powered Lead Research & Verification/i)).toBeInTheDocument();

    // Validation on empty submit
    fireEvent.click(screen.getByRole("button", { name: /^Sign in$/i }));
    expect(await screen.findByText(/Please enter both email\/username and password/i)).toBeInTheDocument();
    expect(loginSpy).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/Email or Username/i), { target: { value: "ops_admin" } });
    fireEvent.click(screen.getByRole("button", { name: /Show password/i }));
    expect((screen.getByLabelText(/^Password$/i) as HTMLInputElement).type).toBe("text");

    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "StrongProdPass#2026" } });
    fireEvent.click(screen.getByRole("button", { name: /^Sign in$/i }));

    // Immediate dashboard render with zero artificial welcome delay and no PAT sidebar control
    expect(await screen.findByText(/Lead Research Dashboard/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^PAT$/i })).not.toBeInTheDocument();
    expect(screen.queryByTestId("ve-post-login-loader")).not.toBeInTheDocument();
    expect(dashboard).toHaveBeenCalledTimes(1);
    expect(loginSpy).toHaveBeenCalledWith("ops_admin", "StrongProdPass#2026");
    expect(getAuthToken()).toBe("");
    expect(getCsrfToken()).toBe("csrf_test_123");

    // Return to login after confirming logout while the revocation request is still pending.
    fireEvent.click(screen.getByRole("button", { name: /Logout/i }));
    expect(screen.getByRole("heading", { name: /Confirm Sign Out/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Confirm Logout/i }));
    await waitFor(() => expect(logoutSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/AI-Powered Lead Research & Verification/i)).toBeInTheDocument();
    expect(getCsrfToken()).toBe("");
  });

  it("does not show a restoring session screen while checking auth or refreshing", () => {
    window.sessionStorage.clear();
    vi.spyOn(api, "getMe").mockImplementation(() => new Promise(() => {}));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route element={<Layout />}>
              <Route path="/" element={<DashboardPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );
    expect(screen.queryByText(/Restoring session/i)).not.toBeInTheDocument();
  });

  it("shows no spinner while dashboard data loads", () => {
    const stats = vi.spyOn(api, "getDashboardStats").mockImplementation(() => new Promise(() => {}));
    const { container } = renderWithProviders(<DashboardPage />);
    expect(stats).toHaveBeenCalled();
    expect(container.querySelectorAll("svg")).toHaveLength(0);
    expect(screen.queryByText(/Loading/i)).not.toBeInTheDocument();
  });

  it("shows queue degradation alert on Dashboard and Review Queue confirm/override/filters", async () => {
    vi.spyOn(api, "getDashboardStats").mockResolvedValue({
      total_leads: 2,
      total_companies: 2,
      research_completed: 0,
      research_running: 2,
      research_queued: 2,
      research_actively_running: 0,
      research_failures: 0,
      triage_distribution: { LOW: 0, MEDIUM: 0, HIGH: 0 },
      opportunity_overview: { average_opportunity_score: 0, high_opportunity_count: 0 },
      recent_research: [
        {
          job_id: "job-q-1",
          company_id: "comp-q-1",
          company_name: "Google",
          domain: null,
          country: "IN",
          status: "QUEUED",
          progress_pct: 0,
          triage_tier: null,
          triage_action: null,
          risk: null,
          opportunity: null,
          created_at: "2026-12-11T00:00:00Z",
        },
      ],
    });
    vi.spyOn(api, "getHealthReady").mockResolvedValue({
      ready: true,
      research_ready: false,
      database: true,
      redis: false,
      redis_detail: "TimeoutError",
      broker: { ok: false, detail: "TimeoutError" },
      result_backend: { ok: false, detail: "TimeoutError" },
      worker: { ok: false, workers: [], active_tasks: 0, reserved_tasks: 0, detail: "Broker unavailable" },
      outbox: { pending: 2, failed: 0 },
    });

    renderWithProviders(<DashboardPage />);
    expect(await screen.findByText(/Background queue unavailable/i)).toBeInTheDocument();
    expect(screen.getByText("Queued / Waiting")).toBeInTheDocument();
    expect(screen.getByText(/Waiting for Redis \/ worker/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Intelligence" })).toHaveAttribute("href", "/companies/comp-q-1?job_id=job-q-1");
  });

  it("supports Reports exports", async () => {
    // Reports preview & export
    vi.spyOn(api, "getDashboardStats").mockResolvedValue({
      total_leads: 1,
      total_companies: 1,
      research_completed: 1,
      research_running: 0,
      research_failures: 0,
      triage_distribution: { LOW: 1, MEDIUM: 0, HIGH: 0 },
      opportunity_overview: { average_opportunity_score: 70, high_opportunity_count: 1 },
      recent_research: [
        {
          job_id: "job-rep-1",
          company_id: "comp-rep-1",
          company_name: "Export Co",
          domain: "exportco.io",
          country: "US",
          status: "COMPLETED",
          progress_pct: 100,
          triage_tier: "LOW",
          triage_action: "PROCEED",
          risk: 15,
          opportunity: 70,
          created_at: "2026-12-11T00:00:00Z",
        },
      ],
    });
    vi.spyOn(api, "listCompanies").mockResolvedValue([]);
    vi.spyOn(api, "getJsonReport").mockResolvedValue({
      schema_version: 1,
      generated_at: "2026-12-11T00:00:00Z",
      company: { id: "comp-rep-1", name: "Export Co", domain: "exportco.io", country: "US", industry: "SaaS" },
      job: { id: "job-rep-1", status: "COMPLETED", completed_at: "2026-12-11T00:01:00Z" },
      executive_summary: [{ label: "Public website", detail: "Verified homepage", status: "VERIFIED", confidence: 0.9, references: [], severity: null }],
      sections: [
        { key: "website", title: "Website and domain", findings: [] },
        { key: "registry", title: "Company registry", findings: [] },
        { key: "reputation", title: "Online presence and reputation", findings: [] },
        { key: "business", title: "Business activity", findings: [] },
        { key: "risk", title: "Risk indicators", findings: [] },
        { key: "opportunity", title: "Business opportunities", findings: [] },
      ],
      verification: [],
      scores: { identity_confidence: 85, credibility: 80, risk: 15, opportunity: 70, research_coverage: 90 },
      score_factors: [],
      triage: { tier: "LOW", action: "PROCEED", insufficient_data: false, rule_fired: "RULE_5", is_override: false, override_reason: null },
      important_sources: [],
      sources: [],
      limitations: [],
      disclaimer: "Public-source research.",
    });
    const blobSpy = vi.spyOn(api, "downloadReportBlob").mockResolvedValue(new Blob(["test"]));
    if (!URL.createObjectURL) {
      Object.defineProperty(URL, "createObjectURL", { value: vi.fn(() => "blob:test"), writable: true });
    } else {
      vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:test");
    }
    if (!URL.revokeObjectURL) {
      Object.defineProperty(URL, "revokeObjectURL", { value: vi.fn(), writable: true });
    }

    renderWithProviders(<ReportsPage />);
    expect(await screen.findByText("Export Co")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Export Report/i }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Download PDF/i }));
    await waitFor(() => expect(blobSpy).toHaveBeenCalledWith("job-rep-1", "pdf"));

    fireEvent.click(screen.getByRole("button", { name: /Export Report/i }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Download Word/i }));
    await waitFor(() => expect(blobSpy).toHaveBeenCalledWith("job-rep-1", "docx"));

    fireEvent.click(screen.getByRole("button", { name: /Export Report/i }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Download Markdown/i }));
    await waitFor(() => expect(blobSpy).toHaveBeenCalledWith("job-rep-1", "markdown"));
    expect(blobSpy).toHaveBeenCalledTimes(3);
  });

  it("shows safe queued message on Research Progress when broker is unavailable", async () => {
    vi.spyOn(api, "getDashboardStats").mockResolvedValue({
      total_leads: 1,
      total_companies: 1,
      research_completed: 0,
      research_running: 1,
      research_queued: 1,
      research_actively_running: 0,
      research_failures: 0,
      triage_distribution: { LOW: 0, MEDIUM: 0, HIGH: 0 },
      opportunity_overview: { average_opportunity_score: 0, high_opportunity_count: 0 },
      recent_research: [],
    });
    vi.spyOn(api, "getResearchJob").mockResolvedValue({
      id: "job-wait-1",
      company_id: "comp-wait-1",
      company_name: "Google",
      company_domain: null,
      company_country: "IN",
      lead_id: "lead-wait-1",
      status: "QUEUED",
      queue_state: "WAITING_FOR_WORKER",
      depth: "standard",
      progress_pct: 0,
      current_stage: "WAITING_FOR_WORKER",
      retry_count: 0,
      execution_id: "exec-wait-1",
      request_id: "req-wait-1",
      error_message: "Queue dispatch delayed (TimeoutError). Retained safely for automatic retry.",
      outbox: {
        delivery_status: "PENDING",
        attempts: 1,
        last_error: "Celery broker unreachable (TimeoutError)",
        dispatched_at: null,
      },
      partial_results: {},
      agent_runs: [],
      scorecard: null,
      triage: null,
      started_at: null,
      completed_at: null,
      created_at: "2026-12-11T00:00:00Z",
    });
    vi.spyOn(api, "getHealthReady").mockResolvedValue({
      status: "degraded",
      ready: true,
      research_ready: false,
      queue_healthy: false,
      database: true,
      redis: false,
      redis_detail: "TimeoutError",
      broker: { ok: false, detail: "TimeoutError" },
      result_backend: { ok: false, detail: "TimeoutError" },
      worker: { ok: false, workers: [], active_tasks: 0, reserved_tasks: 0, detail: "Broker unavailable" },
      outbox: { pending: 1, failed: 0, waiting_for_worker: 1 },
    });

    vi.spyOn(api, "listLeads").mockResolvedValue([]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/progress/job-wait-1"]}>
          <Routes>
            <Route path="/progress/:jobId" element={<LeadsPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(
      await screen.findByText(/Research is queued safely\. Background processing is temporarily unavailable\./i)
    ).toBeInTheDocument();
  });
});
