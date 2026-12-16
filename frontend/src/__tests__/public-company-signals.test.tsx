import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CompanyReport } from "../components/CompanyReport";
import { api, type CompanyReportData } from "../lib/api";

const baseReport: CompanyReportData = {
  schema_version: 1,
  generated_at: "2026-12-16T08:00:00Z",
  company: { id: "comp-1", name: "Acme Corp", domain: "acme.example", country: "US", industry: "Software" },
  job: { id: "job-1", status: "COMPLETED", completed_at: "2026-12-16T08:00:00Z" },
  executive_summary: [{ label: "Summary", detail: "Verified company.", status: "VERIFIED", confidence: 0.9, severity: null, references: ["S1"] }],
  sections: [
    { key: "website", title: "Website", findings: [] },
    { key: "registry", title: "Registry", findings: [] },
    { key: "reputation", title: "Reputation", findings: [] },
    { key: "business", title: "Business", findings: [] },
    { key: "risk", title: "Risk", findings: [] },
    { key: "opportunity", title: "Opportunity", findings: [] },
  ],
  verification: [],
  scores: null,
  score_factors: [],
  triage: null,
  important_sources: ["S1"],
  sources: [
    {
      reference: "S1",
      title: "GitHub repository acme-corp/sdk",
      url: "https://github.com/acme-corp/sdk",
      source_type: "github_repository",
      status: "PARTIALLY_VERIFIED",
      confidence: 0.85,
      retrieved_at: "2026-12-16T08:00:00Z",
      evidence_ids: ["ev-gh-1"],
      category: "Public technical signal",
      collection_method: "GitHub public API",
      provider: "github",
    },
  ],
  source_activity: [
    {
      source: "GitHub",
      category: "Public technical signal",
      status: "SUCCESS",
      attempts: 1,
      succeeded: 1,
      from_cache: 0,
      reason: null,
      key: "github",
      method: "Public API",
      references: ["S1"],
    },
  ],
  limitations: [],
  disclaimer: "For review only.",
};

const wrap = (report: CompanyReportData) => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <CompanyReport report={report} />
    </QueryClientProvider>,
  );
};

describe("PublicCompanySignals", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([]);
    HTMLElement.prototype.scrollIntoView = vi.fn();
  });

  it("omits the section gracefully on older reports without public_company_signals", () => {
    wrap(baseReport);
    expect(screen.queryByRole("heading", { name: "Public Company Signals" })).not.toBeInTheDocument();
  });

  it("shows repository, description, last-push date, and navigates to evidence on View evidence", () => {
    wrap({
      ...baseReport,
      public_company_signals: {
        status: "COLLECTED",
        organization: "acme-corp",
        organization_url: "https://github.com/acme-corp",
        reason: "Explicitly linked from the verified company website.",
        items: [
          {
            source: "github",
            organization: "acme-corp",
            repository: "sdk",
            description: "Official Python SDK",
            url: "https://github.com/acme-corp/sdk",
            last_pushed_at: "2026-11-15T12:00:00Z",
            references: ["S1"],
          },
        ],
      },
    });

    expect(screen.getByRole("heading", { name: "Public Company Signals" })).toBeInTheDocument();
    expect(screen.getByText("acme-corp/sdk")).toBeInTheDocument();
    expect(screen.getByText("Official Python SDK")).toBeInTheDocument();
    expect(screen.getByText("Last pushed 2026-11-15")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View evidence" }));
    const item = document.querySelector('[data-reference="S1"]');
    expect(item?.closest("details")?.open).toBe(true);
  });

  it("renders a concise empty state when no signals were collected", () => {
    wrap({
      ...baseReport,
      public_company_signals: {
        status: "EMPTY",
        organization: "acme-corp",
        reason: "Confirmed GitHub organization has no non-fork, non-archived public repositories.",
        items: [],
      },
    });

    expect(screen.getByRole("heading", { name: "Public Company Signals" })).toBeInTheDocument();
    expect(screen.getByText("Confirmed GitHub organization has no non-fork, non-archived public repositories.")).toBeInTheDocument();
  });
});
