import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { EvidenceExplorerPage } from "../pages/EvidenceExplorerPage";
import { ConflictResolutionPage } from "../pages/ConflictResolutionPage";
import { SalesOpportunitiesPage } from "../pages/SalesOpportunitiesPage";
import { SettingsPage } from "../pages/SettingsPage";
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

describe("Phase 11 Frontend Pages & API Integration", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    setAuthToken("ve_pat_testtoken");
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
          job_id: "job-1",
          company_id: "comp-1",
          company_name: "Acme Robotics",
          domain: "acmerobotics.example",
          country: "US",
          status: "COMPLETED",
          progress_pct: 100,
          risk: 15,
          opportunity: 75,
          triage_tier: "LOW",
          triage_action: "PROCEED",
          created_at: "2026-12-14T00:00:00Z",
        },
      ],
    });
  });

  it("renders EvidenceExplorerPage with search, duplicate/stale badges, and validated claims", async () => {
    const evSpy = vi.spyOn(api, "getJobEvidence").mockResolvedValue([
      {
        id: "ev-1",
        agent: "A1_WEBSITE",
        title: "Acme Robotics Official",
        summary: "Official site",
        url: "https://acmerobotics.example/",
        normalized_url: "https://acmerobotics.example/",
        source_type: "official_website",
        excerpt: "Industrial robotics and AI automation.",
        verification_status: "VERIFIED",
        confidence: 0.9,
        is_primary_source: true,
        is_syndicated_duplicate: true,
        entity_relevance_score: 0.95,
        authority_rank: 0.85,
        is_stale: true,
        retrieved_at: "2026-12-14T00:00:00Z",
      },
    ]);
    vi.spyOn(api, "getJobClaims").mockResolvedValue([
      {
        id: "cl-1",
        company_id: "comp-1",
        job_id: "job-1",
        claim_type: "service_offering",
        subject: "Acme Robotics",
        claim_text: "Offers: AI automation",
        normalized_value: "AI automation",
        verification_status: "SELF_REPORTED",
        confidence: 0.6,
        source_agent: "A4_BUSINESS",
        independent_source_count: 1,
        validation_notes: "Self-reported on company website.",
        evidence_links: [],
        created_at: "2026-12-14T00:00:00Z",
      },
    ]);

    renderWithProviders(<EvidenceExplorerPage />);
    expect(await screen.findByText("Acme Robotics Official")).toBeInTheDocument();
    expect(screen.getByText("Syndicated Duplicate")).toBeInTheDocument();
    expect(screen.getByText(/Stale/)).toBeInTheDocument();
    expect(await screen.findByText("Offers: AI automation")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search evidence"), { target: { value: "robotics" } });
    await waitFor(() =>
      expect(evSpy).toHaveBeenCalledWith("job-1", expect.objectContaining({ q: "robotics" }))
    );
  });

  it("renders ConflictResolutionPage and submits audited override", async () => {
    vi.spyOn(api, "getJobConflicts").mockResolvedValue([
      {
        id: "c-1",
        field: "company_name",
        values: [
          { source: "lead_input", value: "Acme Robotics" },
          { source: "registry", value: "Acme Holdings LLC" },
        ],
        evidence_ids: ["ev-1"],
        confidence: 0.85,
        severity: "HIGH",
        description: "Material name difference.",
      },
    ]);
    const reviewSpy = vi.spyOn(api, "reviewTriage").mockResolvedValue({});

    renderWithProviders(<ConflictResolutionPage />);
    expect(await screen.findByText("Material name difference.")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Resolution rationale"), {
      target: { value: "Verified parent holding entity." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save Audited Decision" }));
    await waitFor(() =>
      expect(reviewSpy).toHaveBeenCalledWith("job-1", expect.objectContaining({ decision: "OVERRIDE", reason: "Verified parent holding entity." }))
    );
  });

  it("renders SalesOpportunitiesPage with inferred VE recommendations", async () => {
    vi.spyOn(api, "getResearchJob").mockResolvedValue({
      id: "job-1",
      company_id: "comp-1",
      company_name: "Acme Robotics",
      company_domain: "acmerobotics.example",
      company_country: "US",
      lead_id: null,
      status: "COMPLETED",
      depth: "standard",
      progress_pct: 100,
      current_stage: "COMPLETED",
      retry_count: 0,
      execution_id: "exec-1",
      request_id: "req-1",
      error_message: null,
      partial_results: {
        a6_opportunity: {
          outsourcing_suitability: "HIGH",
          company_size_band: "Estimated: 50-200 employees",
          hiring_potential: "Public growth signals observed (unconfirmed hiring need)",
          recommendations: [
            {
              service_area: "Dedicated Developers",
              suitability: "HIGH",
              observed_signal: "Careers page lists engineering roles.",
              potential_requirement: "Potential need to augment engineering capacity (inferred, unconfirmed).",
              suggested_sales_approach: "Lead with consultative discovery call.",
              confidence: 0.78,
              confidence_level: "HIGH",
              assumptions_and_limitations: ["No budget or decision-maker confirmed."],
            },
          ],
        },
      },
      agent_runs: [],
      scorecard: null,
      triage: null,
      started_at: null,
      completed_at: null,
      created_at: "2026-12-14T00:00:00Z",
    });

    renderWithProviders(<SalesOpportunitiesPage />);
    expect(await screen.findByText("Dedicated Developers")).toBeInTheDocument();
    expect(screen.getByText(/Potential Requirement \(Unconfirmed\)/)).toBeInTheDocument();
  });

  it("renders SettingsPage without exposing secrets", async () => {
    vi.spyOn(api, "getMe").mockResolvedValue({
      id: "u-1",
      email: "admin@ve.local",
      full_name: "VE Admin",
      role: "admin",
      is_active: true,
    });
    vi.spyOn(api, "getAuthConfig").mockResolvedValue({ demo_mode: true, demo_username: "admin" });
    vi.spyOn(api, "getProviders").mockResolvedValue({
      providers: [],
      llm: {},
      policy: {
        free_only_mode: true,
        allow_paid_providers: false,
        max_paid_api_cost_usd: 0,
      },
    });

    renderWithProviders(<SettingsPage />);
    expect(await screen.findByText("VE Admin")).toBeInTheDocument();
    expect(screen.getByText("Blocked ($0.00 cap)")).toBeInTheDocument();
    expect(screen.getByText("Server-side only (never exposed to client)")).toBeInTheDocument();
  });

  it("calls evidence, claims, and conflicts endpoints with proper query parameters", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ success: true, data: [], error: null, request_id: "r1", meta: {} }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      )
    );

    await api.getJobEvidence("job-42", { q: "sec", exclude_duplicates: true });
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining("/research/job-42/evidence?q=sec&exclude_duplicates=true"),
      expect.any(Object)
    );

    await api.getJobClaims("job-42");
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining("/research/job-42/claims"),
      expect.any(Object)
    );

    await api.getJobConflicts("job-42");
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringContaining("/research/job-42/conflicts"),
      expect.any(Object)
    );
  });
});
