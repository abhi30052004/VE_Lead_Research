import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CompanyReport } from "../components/CompanyReport";
import { SourcesEvidence } from "../components/SourcesEvidence";
import { api, type CompanyReportData } from "../lib/api";

const source = (reference: string, title: string, category: string) => ({
  reference, title, category, url: `https://example.com/${reference}`, source_type: "official_website", status: "VERIFIED" as const,
  confidence: 0.9, retrieved_at: "2026-12-01T00:00:00Z", evidence_ids: [reference], provider: "public_http", collection_method: "Page fetched directly",
});

const report = {
  company: { id: "c-1", name: "Acme Ltd", domain: "acme.com", country: "GB", industry: null },
  job: { id: "job-1", status: "COMPLETED", completed_at: null },
  sections: [{ key: "website", title: "Website", findings: [{ label: "Public website", detail: "", status: "VERIFIED", confidence: 1, references: ["S1"], severity: null }] }],
  verification: [],
  sources: [source("S1", "Homepage", "Website"), source("S2", "Register entry", "Company registry")],
  source_activity: [
    { source: "Company website", category: "Website", status: "SUCCESS", attempts: 2, succeeded: 2, from_cache: 1, reason: null, key: "website", method: "HTML extraction", references: ["S1"] },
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
  window.localStorage.clear();
  vi.restoreAllMocks();
});

const names = () => within(screen.getByRole("list", { name: "Sources checked" }));

describe("SourcesEvidence", () => {
  it("opens only the selected source's collected records and restores focus on close", async () => {
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([
      { id: "S1", title: "Homepage", summary: "Website business details", excerpt: "sales@acme.com" },
      { id: "S2", title: "Registry", summary: "Registry-only detail", excerpt: "Registration 123" },
    ] as never);
    show(report);
    const trigger = screen.getByRole("button", { name: "Details for Company website" });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = screen.getByRole("dialog");
    expect(await within(dialog).findByText("Website business details")).toBeInTheDocument();
    expect(within(dialog).getByText("sales@acme.com")).toBeInTheDocument();
    expect(within(dialog).queryByText("Registry-only detail")).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("shows a blocked section alongside indexed results and dismisses with Escape", () => {
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([]);
    show({ ...report, source_activity: [{ source: "LinkedIn", key: "linkedin", category: "Social profile", status: "PARTIAL",
      attempts: 1, succeeded: 0, from_cache: 0, reason: "Login is required.", profiles: [{ platform: "linkedin", url: "https://www.linkedin.com/company/acme",
        sections: [{ section: "about", status: "PARTIAL", direct_status: "LOGIN_WALL", reason: "Login is required." },
          { section: "posts", status: "NOT_FOUND", direct_status: "RESTRICTED" }],
        collected: [{ section: "about", text: "Acme indexed business description", url: "https://www.linkedin.com/company/acme/about", method: "Indexed search excerpt", retrieved_at: "2026-12-01", evidence_id: "e1" }],
      }] }] });
    fireEvent.click(screen.getByRole("button", { name: "Details for LinkedIn" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Acme indexed business description")).toBeInTheDocument();
    expect(within(dialog).getByText(/Direct access: LOGIN WALL/)).toBeInTheDocument();
    expect(within(dialog).getByText("No details collected for this section.")).toBeInTheDocument();
    fireEvent(dialog, new Event("cancel", { bubbles: false, cancelable: true }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("explains when the selected source collected nothing", () => {
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([]);
    show(report);
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(screen.getByRole("button", { name: "Details for GDELT news index" }));
    expect(within(screen.getByRole("dialog")).getByText("No details were collected from this source in this run.")).toBeInTheDocument();
  });

  it("shows totals that match the rows, the failure reason and the exact evidence link", () => {
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([]);
    show(report);
    expect(screen.getByRole("button", { name: "Success" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByRole("heading", { name: "Research Sources & Evidence" })).toBeInTheDocument();
    expect(screen.getByText("Acme Ltd research report")).toBeInTheDocument();
    for (const [label, value] of [["Sources attempted", "2"], ["Successful", "1"], ["Restricted", "0"], ["Failed", "1"], ["Nothing found", "0"]])
      expect(screen.getByText(label, { selector: "dt" }).nextSibling).toHaveTextContent(value);
    expect(screen.getAllByText(/collected 2026-12-01 00:00 UTC/)).toHaveLength(2);
    expect(names().getByText("HTML extraction")).toBeInTheDocument();
    expect(screen.getByText("The source did not respond in time.")).toBeInTheDocument();
    expect(screen.getByText("Supports: Public website")).toBeInTheDocument();
    expect(screen.getByText("S1 — Homepage")).toHaveAttribute("href", "https://example.com/S1");
    expect(screen.getByText("Not used in this run (1)")).toBeInTheDocument();
  });

  it("filters by result, category and text", () => {
    show(report);
    fireEvent.click(screen.getByRole("button", { name: "Failed" }));
    expect(names().getByText("GDELT news index")).toBeInTheDocument();
    expect(names().queryByText("Company website")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(screen.getByLabelText("Category"));
    fireEvent.click(screen.getByRole("option", { name: "Company registry" }));
    expect(screen.getByText("S2 — Register entry")).toBeInTheDocument();
    expect(screen.queryByText("S1 — Homepage")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search sources"), { target: { value: "nothing like this" } });
    expect(screen.getByText("No source matches these filters.")).toBeInTheDocument();
  });

  it("keeps pages that were only linked to out of the totals", () => {
    const linked = { source: "Glassdoor", category: "Reputation", status: "LINK_ONLY", attempts: 0, succeeded: 0, from_cache: 0, reason: null, key: "glassdoor", references: ["S2"] };
    show({ ...report, source_activity: [...report.source_activity!, linked] } as CompanyReportData);
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByText("Sources attempted").nextSibling).toHaveTextContent("2");
    expect(names().getByText("Link found, not opened")).toBeInTheDocument();
  });

  it("does not link to a page that is not the company's own record", () => {
    show({ ...report, sources: [report.sources[0], { ...report.sources[1], direct_link: false, record_id: "U123" }] });
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByText("No direct record link · Record U123")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Register entry/, hidden: true })).not.toBeInTheDocument();
  });

  it("opens the supporting card and its evidence when a reference is clicked, even if a filter hides it", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.stubGlobal("CSS", { escape: (value: string) => value });
    vi.spyOn(api, "getJobEvidence").mockResolvedValue([{ id: "S1", title: "Homepage", summary: "What the page said", excerpt: "" }] as never);
    const full = {
      ...report, executive_summary: [], score_factors: [], important_sources: [], limitations: [], disclaimer: "", triage: null, scores: null,
      financial_intelligence: { disclosure_status: "NOT_AVAILABLE", business_maturity: "Established", evidence_ids: [] },
      regulatory_news_intelligence: { items: [{ category: "NEWS", evidence_id: "S2" }], material_regulatory_actions: [] },
    } as unknown as CompanyReportData;
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <CompanyReport report={full} />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Failed" }));
    fireEvent.click(screen.getByRole("button", { name: "S1" }));
    const entry = screen.getByText("S1 — Homepage").closest("li")!;
    expect(entry.closest("details")).toHaveAttribute("open");
    expect(entry).toHaveFocus();
    expect((await screen.findByText("What the page said")).closest("details")).toHaveAttribute("open");
    expect(screen.getByRole("button", { name: "S2" })).toBeInTheDocument();
    expect(screen.getByText(/Maturity: Established/)).toHaveTextContent("No source recorded");
    vi.unstubAllGlobals();
  });

  it("still lists the evidence of an older report that has no attempt record", () => {
    show({ ...report, source_activity: undefined, source_summary: undefined });
    expect(screen.getByText("Source attempts were not recorded for this run.")).toBeInTheDocument();
    expect(screen.getByText("Evidence sources (2)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Success" })).not.toBeInTheDocument();
  });

  it("resizes, collapses, expands, and remembers the Research Sources & Evidence sidebar preferences", () => {
    const full = {
      ...report,
      executive_summary: [],
      score_factors: [],
      important_sources: [],
      limitations: [],
      disclaimer: "",
      triage: null,
      scores: null,
    } as unknown as CompanyReportData;

    const renderReport = () =>
      render(
        <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
          <CompanyReport report={full} />
        </QueryClientProvider>,
      );

    const { unmount } = renderReport();

    // Open by default
    const sidebar = screen.getByLabelText("Research Sources & Evidence sidebar");
    expect(sidebar).toHaveStyle("--evidence-width: 420px");
    expect(screen.getByRole("heading", { name: "Research Sources & Evidence" })).toBeVisible();
    expect(screen.queryByRole("separator")).not.toBeInTheDocument();

    // Collapse into vertical rail
    fireEvent.click(screen.getByRole("button", { name: "Collapse Research Sources & Evidence" }));
    expect(screen.getByRole("button", { name: "Expand Research Sources & Evidence" })).toBeInTheDocument();

    // Remount and confirm collapsed state is remembered
    unmount();
    renderReport();
    expect(screen.getByRole("button", { name: "Expand Research Sources & Evidence" })).toBeInTheDocument();

    // Expand back and confirm sidebar is restored
    fireEvent.click(screen.getByRole("button", { name: "Expand Research Sources & Evidence" }));
    expect(screen.getByLabelText("Research Sources & Evidence sidebar")).toHaveStyle("--evidence-width: 420px");
  });
});
