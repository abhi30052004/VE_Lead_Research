import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SourcesEvidence } from "../components/SourcesEvidence";
import { api, type CompanyReportData } from "../lib/api";

const source = (reference: string, title: string, category: string) => ({
  reference, title, category, url: `https://example.com/${reference}`, source_type: "official_website", status: "VERIFIED" as const,
  confidence: 0.9, retrieved_at: "2026-12-01T00:00:00Z", evidence_ids: [reference], provider: "public_http", collection_method: "Page fetched directly",
});

const report = {
  job: { id: "job-1", status: "COMPLETED", completed_at: null },
  sections: [{ key: "website", title: "Website", findings: [{ label: "Public website", detail: "", status: "VERIFIED", confidence: 1, references: ["S1"], severity: null }] }],
  verification: [],
  sources: [source("S1", "Homepage", "Website"), source("S2", "Register entry", "Company registry")],
  source_activity: [
    { source: "Company website", category: "Website", status: "SUCCESS", attempts: 2, succeeded: 2, from_cache: 1, reason: null },
    { source: "GDELT news index", category: "News", status: "FAILED", attempts: 1, succeeded: 0, from_cache: 0, reason: "The source did not respond in time." },
    { source: "Tavily search", category: "Web search", status: "DISABLED", attempts: 0, succeeded: 0, from_cache: 0, reason: "Switched off in this system's settings." },
  ],
  source_summary: { attempted: 2, successful: 1, partial: 0, restricted: 0, failed: 1, not_found: 0, verified_evidence: 2 },
} as unknown as CompanyReportData;

const show = (data: CompanyReportData) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SourcesEvidence report={data} />
    </QueryClientProvider>,
  );

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("SourcesEvidence", () => {
  it("shows totals, failure reasons and what each source supports", () => {
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([]);
    show(report);
    expect(screen.getByRole("heading", { name: "Research Sources & Evidence" })).toBeInTheDocument();
    expect(screen.getByText("Attempted").nextSibling).toHaveTextContent("2");
    expect(screen.getByText("The source did not respond in time.")).toBeInTheDocument();
    expect(screen.getByText("Supports: Public website")).toBeInTheDocument();
    expect(screen.getByText("S1 — Homepage")).toHaveAttribute("href", "https://example.com/S1");
  });

  it("filters by category, attempt status and text", () => {
    show(report);
    const attempts = within(screen.getByRole("list", { name: "Sources attempted" }));
    fireEvent.change(screen.getByLabelText("Attempt status"), { target: { value: "FAILED" } });
    expect(attempts.getByText("GDELT news index")).toBeInTheDocument();
    expect(attempts.queryByText("Company website")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Category"), { target: { value: "Company registry" } });
    expect(screen.getByText("S2 — Register entry")).toBeInTheDocument();
    expect(screen.queryByText("S1 — Homepage")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search evidence"), { target: { value: "nothing like this" } });
    expect(screen.getByText("No evidence source matches these filters.")).toBeInTheDocument();
  });

  it("says so when an older report has no attempt record", () => {
    show({ ...report, source_activity: undefined, source_summary: undefined });
    expect(screen.getByText("Source attempts were not recorded for this run.")).toBeInTheDocument();
  });
});
