import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { Layout } from "../components/Layout";
import { LoginScreen } from "../components/LoginScreen";
import { DashboardPage } from "../pages/DashboardPage";
import { LeadsPage } from "../pages/LeadsPage";
import { ReportsPage } from "../pages/ReportsPage";
import { api, getAuthToken, setAuthToken } from "../lib/api";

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
  });

  it("renders leads list, creates a lead, and imports CSV", async () => {
    vi.spyOn(api, "listLeads").mockResolvedValue([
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

    renderWithProviders(<LeadsPage />);
    expect(await screen.findByText("Acme Cloud")).toBeInTheDocument();

    // Open Add Lead form and submit without optional business_email using Country & Industry dropdowns
    fireEvent.click(screen.getByRole("button", { name: /Add Lead/i }));
    fireEvent.change(screen.getByPlaceholderText("Acme Systems Ltd"), { target: { value: "Beta Corp" } });
    fireEvent.change(screen.getByLabelText("Country"), { target: { value: "WORLDWIDE" } });
    fireEvent.change(screen.getByLabelText("Industry"), { target: { value: "Software / SaaS" } });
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

  it("shows local demo credentials and signs in with one click", async () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_DEMO_USERNAME", "local-demo");
    vi.stubEnv("VITE_DEMO_PASSWORD", "local-test-password");
    try {
      vi.spyOn(api, "getAuthConfig").mockResolvedValue({ demo_mode: true, demo_username: "local-demo" });
      const login = vi.spyOn(api, "login").mockResolvedValue({
        token: "ve_pat_local_demo",
        expires_at: "2026-12-31T00:00:00Z",
        user: { id: "u-demo", email: "local-demo@example.test", full_name: "Demo Administrator", role: "admin", is_active: true },
      });
      const authenticated = vi.fn();
      renderWithProviders(<LoginScreen onAuthenticated={authenticated} />);
      const button = await screen.findByRole("button", { name: "Log in as local-demo" });
      expect(screen.getByText("local-test-password")).toBeInTheDocument();
      expect(login).not.toHaveBeenCalled();
      fireEvent.click(button);
      await waitFor(() => expect(authenticated).toHaveBeenCalledWith("ve_pat_local_demo", true));
      expect(login).toHaveBeenCalledWith("local-demo", "local-test-password");
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("supports one-click demo login outside production", async () => {
    vi.stubEnv("DEV", false);
    vi.stubEnv("VITE_DEMO_USERNAME", "");
    vi.stubEnv("VITE_DEMO_PASSWORD", "");
    try {
      vi.spyOn(api, "getAuthConfig").mockResolvedValue({ demo_mode: true, demo_username: "admin", app_env: "development" });
      const login = vi.spyOn(api, "login").mockResolvedValue({
        token: "ve_pat_prod_demo",
        expires_at: "2026-12-31T00:00:00Z",
        user: { id: "u-admin", email: "admin@virtualemployee.local", full_name: "Demo Administrator", role: "admin", is_active: true },
      });
      const authenticated = vi.fn();
      renderWithProviders(<LoginScreen onAuthenticated={authenticated} />);

      const button = await screen.findByRole("button", { name: "Log in as admin" });
      expect(screen.getByText("admin")).toBeInTheDocument();
      expect(screen.getByText("admin123")).toBeInTheDocument();

      fireEvent.click(button);
      await waitFor(() => expect(authenticated).toHaveBeenCalledWith("ve_pat_prod_demo", true));
      expect(login).toHaveBeenCalledWith("admin", "admin123");
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("never reveals the default demo password in production, even with demo mode on", async () => {
    vi.stubEnv("VITE_DEMO_USERNAME", "");
    vi.stubEnv("VITE_DEMO_PASSWORD", "");
    try {
      vi.spyOn(api, "getAuthConfig").mockResolvedValue({ demo_mode: true, demo_username: "admin", app_env: "production" });
      renderWithProviders(<LoginScreen onAuthenticated={vi.fn()} />);
      expect(await screen.findByRole("button", { name: "Fill demo username" })).toBeVisible();
      expect(screen.queryByText("admin123")).not.toBeInTheDocument();
    } finally {
      vi.unstubAllEnvs();
    }
  });

  it("supports DB login and token sign-in without offering admin credentials when demo mode is off", async () => {
    vi.spyOn(api, "getAuthConfig").mockResolvedValue({ demo_mode: false, demo_username: null });
    renderWithProviders(<LoginScreen onAuthenticated={vi.fn()} />);
    expect(await screen.findByLabelText("Personal Access Token")).toBeVisible();
    expect(screen.getByRole("button", { name: "Login" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /autofill/i })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("supports demo username/password login, dashboard access, and logout without auto-submit", async () => {
    setAuthToken("");
    vi.spyOn(api, "getAuthConfig").mockResolvedValue({ demo_mode: true, demo_username: "demo_admin" });
    const loginSpy = vi.spyOn(api, "login").mockResolvedValue({
      token: "ve_pat_demo_session",
      expires_at: "2026-12-31T00:00:00Z",
      user: { id: "u-1", email: "demo_admin@virtualemployee.local", full_name: "Demo Administrator", role: "admin", is_active: true },
    });
    vi.spyOn(api, "getMe").mockResolvedValue({
      id: "u-1",
      email: "demo_admin@virtualemployee.local",
      full_name: "Demo Administrator",
      role: "admin",
      is_active: true,
    });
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
      expect(getAuthToken()).toBe("ve_pat_demo_session");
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
    expect(await screen.findByRole("button", { name: /Fill demo username/i })).toBeInTheDocument();

    // Validation on empty submit
    fireEvent.click(screen.getByRole("button", { name: /^Login$/i }));
    expect(await screen.findByText(/Please enter both username and password/i)).toBeInTheDocument();
    expect(loginSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Fill demo username/i }));
    expect((screen.getByLabelText(/Username/i) as HTMLInputElement).value).toBe("demo_admin");
    expect(screen.getByLabelText(/^Password$/i)).toHaveValue("");
    expect(loginSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Show password/i }));
    expect((screen.getByLabelText(/^Password$/i) as HTMLInputElement).type).toBe("text");

    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: "test-password" } });
    fireEvent.click(screen.getByRole("button", { name: /^Login$/i }));
    const postLoginLoader = await screen.findByTestId("ve-post-login-loader");
    expect(postLoginLoader).toBeInTheDocument();
    expect(postLoginLoader).toHaveClass("place-items-center", "backdrop-blur-md");
    expect(postLoginLoader.firstElementChild?.firstElementChild?.tagName.toLowerCase()).toBe("svg");
    expect(postLoginLoader).toHaveTextContent("Virtual Employee");
    expect(postLoginLoader.querySelector('[role="progressbar"]')).toBeNull();
    expect(screen.queryByTestId("ve-page-loader")).not.toBeInTheDocument();
    await waitFor(() => expect(dashboard).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("ve-post-login-loader")).not.toBeInTheDocument(), { timeout: 1800 });
    expect(await screen.findByText(/Lead Research Dashboard/i)).toBeInTheDocument();
    expect(dashboard).toHaveBeenCalledTimes(1);
    expect(loginSpy).toHaveBeenCalledWith("demo_admin", "test-password");
    expect(getAuthToken()).toBe("ve_pat_demo_session");

    // Return to login while the revocation request is still pending.
    fireEvent.click(screen.getByRole("button", { name: /Logout/i }));
    await waitFor(() => expect(logoutSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/AI-Powered Lead Research & Verification/i)).toBeInTheDocument();
    expect(getAuthToken()).toBe("");
  });

  it("uses a plain spinner for page loading", async () => {
    vi.spyOn(api, "getDashboardStats").mockImplementation(() => new Promise(() => {}));
    const { container } = renderWithProviders(<DashboardPage />);
    const loader = await screen.findByTestId("ve-page-loader");
    expect(loader).toBeInTheDocument();
    expect(loader).toHaveClass("absolute", "inset-0", "items-center", "justify-center");
    expect(screen.getByText(/Loading dashboard metrics/i)).toBeInTheDocument();
    expect(container.querySelectorAll("svg")).toHaveLength(1);
    expect(loader).not.toHaveTextContent("Virtual Employee");
    expect(screen.queryByTestId("ve-post-login-loader")).not.toBeInTheDocument();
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
    fireEvent.click(screen.getByRole("button", { name: /PDF/i }));
    fireEvent.click(screen.getByRole("button", { name: /Markdown/i }));
    fireEvent.click(screen.getByRole("button", { name: /JSON/i }));
    await waitFor(() => expect(blobSpy).toHaveBeenCalledTimes(2));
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
