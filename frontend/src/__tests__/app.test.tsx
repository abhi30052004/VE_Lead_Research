import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { LeadsPage } from "../pages/LeadsPage";
import { ResearchProgressPage } from "../pages/ResearchProgressPage";
import { ReviewQueuePage } from "../pages/ReviewQueuePage";
import { api, setAuthToken } from "../lib/api";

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
});
