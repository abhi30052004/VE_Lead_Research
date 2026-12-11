import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { Layout } from "../components/Layout";
import { DashboardPage } from "../pages/DashboardPage";
import { LeadsPage } from "../pages/LeadsPage";
import { ResearchProgressPage } from "../pages/ResearchProgressPage";
import { ReviewQueuePage } from "../pages/ReviewQueuePage";
import { ProvidersAdminPage } from "../pages/ProvidersAdminPage";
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

    // Open Add Lead form and submit
    fireEvent.click(screen.getByRole("button", { name: /Add Lead/i }));
    fireEvent.change(screen.getByPlaceholderText("Acme Systems Ltd"), { target: { value: "Beta Corp" } });
    fireEvent.change(screen.getByPlaceholderText("founder@acmesystems.com"), { target: { value: "ops@betacorp.io" } });
    fireEvent.change(screen.getByPlaceholderText("US / GB / IN"), { target: { value: "GB" } });
    fireEvent.click(screen.getByRole("button", { name: /Create & Start Research/i }));

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));

    // CSV import
    const file = new File(["company_name,business_email,country\nX,a@x.com,US"], "leads.csv", { type: "text/csv" });
    fireEvent.change(screen.getByTestId("csv-upload-input"), { target: { files: [file] } });
    expect(await screen.findByText(/CSV Import complete:/i)).toBeInTheDocument();
    expect(importSpy).toHaveBeenCalledTimes(1);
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

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/progress/job-term-1"]}>
          <Routes>
            <Route path="/progress/:jobId" element={<ResearchProgressPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText(/Research Progress: Partial Co/i)).toBeInTheDocument();
    expect(screen.getByText(/Provider timeout/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Retry Job/i })).toBeInTheDocument();
    expect(getJobSpy).toHaveBeenCalledTimes(1);
  });

  it("renders review queue and error state", async () => {
    vi.spyOn(api, "getReviewQueue").mockRejectedValue(new Error("Service unavailable"));
    renderWithProviders(<ReviewQueuePage />);
    expect(await screen.findByText(/Service unavailable/i)).toBeInTheDocument();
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
    vi.spyOn(api, "getDashboardStats").mockResolvedValue({
      total_leads: 0,
      total_companies: 0,
      research_completed: 0,
      research_running: 0,
      research_failures: 0,
      triage_distribution: { LOW: 0, MEDIUM: 0, HIGH: 0 },
      opportunity_overview: { average_opportunity_score: 0, high_opportunity_count: 0 },
      recent_research: [],
    });
    const logoutSpy = vi.spyOn(api, "logout").mockResolvedValue({ logged_out: true });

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

    expect(await screen.findByText(/AI-Powered Lead Research & Verification/i)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Login as Demo Admin/i })).toBeInTheDocument();

    // Validation on empty submit
    fireEvent.click(screen.getByRole("button", { name: /^Login$/i }));
    expect(await screen.findByText(/Please enter both username and password/i)).toBeInTheDocument();
    expect(loginSpy).not.toHaveBeenCalled();

    // Fill Only populates without auto-submitting
    fireEvent.click(screen.getByRole("button", { name: /Fill Only/i }));
    expect((screen.getByLabelText(/Username/i) as HTMLInputElement).value).toBe("demo_admin");
    expect((screen.getByLabelText(/^Password$/i) as HTMLInputElement).value).toBe("DemoAdmin@123");
    expect(loginSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Show password/i }));
    expect((screen.getByLabelText(/^Password$/i) as HTMLInputElement).type).toBe("text");

    // One-click "Login as Demo Admin" button logs straight in
    fireEvent.click(screen.getByRole("button", { name: /Login as Demo Admin/i }));
    expect(await screen.findByText(/Lead Research Dashboard/i)).toBeInTheDocument();
    expect(loginSpy).toHaveBeenCalledWith("demo_admin", "DemoAdmin@123");
    expect(getAuthToken()).toBe("ve_pat_demo_session");

    // Logout -> returns to Login screen
    fireEvent.click(screen.getByRole("button", { name: /Logout/i }));
    await waitFor(() => expect(logoutSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/AI-Powered Lead Research & Verification/i)).toBeInTheDocument();
    expect(getAuthToken()).toBe("");
  });

  it("displays ENABLED, DISABLED, ERROR, and QUOTA_EXCEEDED provider statuses and refreshes on health probe", async () => {
    vi.spyOn(api, "getProviders").mockResolvedValue({
      llm: { configured_mode: "groq", groq_primary_model: "openai/gpt-oss-120b", groq_configured: true, fallback_chain: ["groq"] },
      providers: [
        { provider: "tavily", configured: true, monthly_limit: 1000, monthly_limit_meaning: "1000/month", monthly_used: 2, status: "ENABLED", detail: "Authenticated (Researcher, 998 credits remaining)", checked_at: "2026-12-11T00:00:00Z" },
        { provider: "firecrawl", configured: false, monthly_limit: 0, monthly_limit_meaning: "disabled", monthly_used: 0, status: "DISABLED", detail: "Monthly limit set to 0", checked_at: "2026-12-11T00:00:00Z" },
      ],
    });
    vi.spyOn(api, "getProvidersUsage").mockResolvedValue({
      month: "2026-12",
      usage: [],
      cache: { total_entries: 1, active_entries: 1 },
      llm: {},
    });
    const probeSpy = vi.spyOn(api, "probeProvidersHealth").mockResolvedValue({
      llm: { configured_mode: "groq" },
      providers: [
        { provider: "tavily", configured: true, monthly_limit: 1000, monthly_limit_meaning: "1000/month", monthly_used: 1000, status: "QUOTA_EXCEEDED", detail: "Quota exhausted", checked_at: "2026-12-11T00:01:00Z" },
        { provider: "firecrawl", configured: true, monthly_limit: 1000, monthly_limit_meaning: "1000/month", monthly_used: 0, status: "ERROR", detail: "Authentication failed (HTTP 401)", checked_at: "2026-12-11T00:01:00Z" },
      ],
    });

    renderWithProviders(<ProvidersAdminPage />);
    expect(await screen.findByText("ENABLED")).toBeInTheDocument();
    expect(screen.getByText("DISABLED")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Run Live Health Probe/i }));
    await waitFor(() => expect(probeSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("QUOTA_EXCEEDED")).toBeInTheDocument();
    expect(screen.getByText("ERROR")).toBeInTheDocument();
  });
});
