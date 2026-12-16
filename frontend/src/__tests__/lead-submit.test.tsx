import type React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { api, ApiError, type LeadItem, type ResearchJobDetail } from "../lib/api";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import * as files from "../lib/saveFile";
import { LeadHistoryPage } from "../pages/LeadHistoryPage";
import { LeadsPage } from "../pages/LeadsPage";

function renderPage(page: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        {page}
      </MemoryRouter>
    </QueryClientProvider>
  );
  return qc;
}

function openFormAndSubmit() {
  renderPage(<LeadsPage />);
  fireEvent.click(screen.getByRole("button", { name: "Add Lead" }));
  fireEvent.change(screen.getByLabelText("Company Name *"), { target: { value: "Acme Ltd" } });
  fireEvent.click(screen.getByRole("button", { name: "Create & Start Research" }));
}

describe("Lead submission", () => {
  it("shows the progress report straight away and restores the input if saving fails", async () => {
    vi.spyOn(api, "listLeads").mockResolvedValue([]);
    const read = vi.spyOn(api, "getResearchJob");
    let fail: (reason: Error) => void = () => {};
    const create = vi.spyOn(api, "createLead").mockImplementation(() => new Promise((_resolve, reject) => { fail = reject; }));

    openFormAndSubmit();

    expect(await screen.findByText("Research Progress: Acme Ltd")).toBeInTheDocument();
    expect(screen.getByText(/Status: STARTING/)).toBeInTheDocument();
    expect(screen.queryByTestId("brand-loader")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Company Name *")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add Lead" })).toBeDisabled();
    expect(read).not.toHaveBeenCalled();

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    fail(new ApiError(500, "HTTP_500", "Could not save lead"));

    expect(await screen.findByText("Could not save lead")).toBeInTheDocument();
    expect(screen.getByLabelText("Company Name *")).toHaveValue("Acme Ltd");
    expect(screen.queryByText("Research Progress: Acme Ltd")).not.toBeInTheDocument();
  });

  it("keeps the report open while the first progress update is on its way", async () => {
    vi.spyOn(api, "listLeads").mockResolvedValue([]);
    vi.spyOn(api, "createLead").mockResolvedValue(lead("Acme Ltd", "QUEUED"));
    const read = vi.spyOn(api, "getResearchJob").mockImplementation(() => new Promise(() => {}));
    openFormAndSubmit();
    await waitFor(() => expect(read).toHaveBeenCalledWith("job-Acme Ltd", expect.anything()));
    expect(screen.getByText("Research Progress: Acme Ltd")).toBeInTheDocument();
    expect(screen.queryByLabelText("Loading research job progress")).not.toBeInTheDocument();
  });
});

function lead(name: string, jobStatus: string): LeadItem {
  return {
    id: name, company_id: name, source: "ui", company_name: name, website: null, country: "GB", industry: null,
    status: "RESEARCHING", latest_job_id: `job-${name}`, latest_job_status: jobStatus, triage_tier: null,
    triage_action: null, triage_rule: null, created_at: "2026-12-16T00:00:00Z", updated_at: "2026-12-16T00:00:00Z",
  };
}

describe("Lead lists", () => {
  const byGroup = (groups: Record<string, LeadItem[]>) =>
    vi.spyOn(api, "listLeads").mockImplementation(async (params) => groups[params?.research || ""] || []);

  it("lists leads in progress on Leads & Research and the rest in the history", async () => {
    byGroup({
      active: [lead("Busy Ltd", "RUNNING")],
      finished: [lead("Done Ltd", "COMPLETED"), lead("Half Ltd", "PARTIAL")],
      failed: [lead("Broken Ltd", "FAILED")],
    });
    renderPage(<LeadsPage />);
    const active = within(await screen.findByRole("table", { name: "In Progress" }));
    expect(active.getByText("Busy Ltd")).toBeInTheDocument();
    expect(screen.getAllByRole("table")).toHaveLength(1);
    cleanup();

    renderPage(<LeadHistoryPage />);
    const done = within(await screen.findByRole("table", { name: "Completed Leads" }));
    expect(done.getByText("Completed")).toBeInTheDocument();
    expect(done.getByText("Partial")).toBeInTheDocument();
    const failed = within(await screen.findByRole("table", { name: "Failed Leads" }));
    expect(failed.getByText("Broken Ltd")).toBeInTheDocument();
    expect(screen.queryByText("Busy Ltd")).not.toBeInTheDocument();
  });

  it("opens and removes a lead in progress from Leads & Research", async () => {
    const groups = { active: [lead("Busy Ltd", "RUNNING")] };
    byGroup(groups);
    const read = vi.spyOn(api, "getResearchJob").mockImplementation(() => new Promise(() => {}));
    const remove = vi.spyOn(api, "deleteLead").mockImplementation(async (id) => {
      groups.active = [];
      return { deleted: true, lead_id: id, company_id: id, company_deleted: true, deleted_job_count: 1 };
    });
    renderPage(<LeadsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Progress" }));
    await waitFor(() => expect(read).toHaveBeenCalledWith("job-Busy Ltd", expect.anything()));
    fireEvent.click(screen.getByRole("button", { name: "Remove Busy Ltd" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm Remove" }));
    expect(await screen.findByText("Research a new company")).toBeInTheDocument();
    expect(remove).toHaveBeenCalledWith("Busy Ltd");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows a lead under Completed Leads once its research finishes", async () => {
    let status = "RUNNING";
    vi.spyOn(api, "listLeads").mockImplementation(async (params) =>
      params?.research === (status === "COMPLETED" ? "finished" : "active") ? [lead("Busy Ltd", status)] : []
    );
    const qc = renderPage(<LeadHistoryPage />);
    expect(await screen.findByText(/No finished research yet/)).toBeInTheDocument();
    status = "COMPLETED";
    // Only the active list polls; the page must look for the finished lead itself.
    await qc.refetchQueries({ queryKey: ["leads", "active"] });
    const done = within(await screen.findByRole("table", { name: "Completed Leads" }));
    expect(done.getByText("Busy Ltd")).toBeInTheDocument();
  });
});

describe("PDF download", () => {
  const job = (status: ResearchJobDetail["status"]): ResearchJobDetail => ({
    id: "job-1", company_id: "c-1", company_name: "Acme & Sons Ltd.", company_domain: null, company_country: "GB", lead_id: "l-1",
    status, depth: "standard", progress_pct: 100, current_stage: status, retry_count: 0, execution_id: "", request_id: "",
    error_message: null, partial_results: {}, agent_runs: [], scorecard: null, triage: null, started_at: null,
    completed_at: "2026-12-16T00:00:00Z", created_at: "2026-12-16T00:00:00Z",
  });
  function renderPanel() {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <ResearchProgressPanel jobId="job-1" />
        </MemoryRouter>
      </QueryClientProvider>
    );
  }

  it("saves the finished report under the company name", async () => {
    vi.spyOn(api, "getResearchJob").mockResolvedValue(job("COMPLETED"));
    const pdf = new Blob(["pdf"]);
    const download = vi.spyOn(api, "downloadReportBlob").mockResolvedValue(pdf);
    const save = vi.spyOn(files, "saveFile").mockImplementation(() => {});
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: "Download PDF" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(pdf, "Acme_Sons_Ltd_report.pdf"));
    expect(download).toHaveBeenCalledWith("job-1", "pdf");
  });

  it("is not offered when research failed", async () => {
    vi.spyOn(api, "getResearchJob").mockResolvedValue(job("FAILED"));
    renderPanel();
    expect(await screen.findByRole("button", { name: "Retry Job" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download PDF" })).not.toBeInTheDocument();
  });
});
