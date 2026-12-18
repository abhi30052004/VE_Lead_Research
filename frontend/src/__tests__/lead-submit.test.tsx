import type React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, type LeadItem, type ResearchJobDetail } from "../lib/api";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import * as files from "../lib/saveFile";
import { LeadHistoryPage } from "../pages/LeadHistoryPage";
import { LeadsPage } from "../pages/LeadsPage";

beforeEach(() => {
  window.localStorage.clear();
});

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
    vi.spyOn(api, "listLeads").mockImplementation(async (params) =>
      params?.research ? groups[params.research] || [] : [...(groups.active || []), ...(groups.finished || []), ...(groups.failed || [])]
    );

  it("keeps Leads & Research focused on intake and shows all tasks in History with group filters", async () => {
    byGroup({
      active: [lead("Busy Ltd", "RUNNING")],
      finished: [lead("Done Ltd", "COMPLETED"), lead("Half Ltd", "PARTIAL")],
      failed: [lead("Broken Ltd", "FAILED")],
    });
    renderPage(<LeadsPage />);
    expect(await screen.findByText("Research a new company")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "In Progress" })).not.toBeInTheDocument();
    cleanup();

    renderPage(<LeadHistoryPage />);
    const all = within(await screen.findByRole("table", { name: "All Tasks" }));
    expect(all.getByText("Busy Ltd")).toBeInTheDocument();
    expect(all.getByText("Done Ltd")).toBeInTheDocument();
    expect(all.getByText("Half Ltd")).toBeInTheDocument();
    expect(all.getByText("Broken Ltd")).toBeInTheDocument();
    expect(screen.getAllByRole("table")).toHaveLength(1);

    const stateSelect = screen.getByLabelText("Filter by task state");
    fireEvent.click(stateSelect);
    fireEvent.click(screen.getByRole("option", { name: "Completed" }));
    await waitFor(() => expect(screen.queryByText("Broken Ltd")).not.toBeInTheDocument());
    expect(screen.getByText("Done Ltd")).toBeInTheDocument();

    fireEvent.click(stateSelect);
    fireEvent.click(screen.getByRole("option", { name: "Failed" }));
    expect(await screen.findByText("Broken Ltd")).toBeInTheDocument();
    expect(screen.queryByText("Done Ltd")).not.toBeInTheDocument();

    fireEvent.click(stateSelect);
    fireEvent.click(screen.getByRole("option", { name: "In Progress" }));
    expect(await screen.findByText("Busy Ltd")).toBeInTheDocument();
    expect(screen.queryByText("Broken Ltd")).not.toBeInTheDocument();
  });

  it("updates All Tasks when an in-progress lead finishes", async () => {
    let status = "RUNNING";
    vi.spyOn(api, "listLeads").mockImplementation(async (params) => {
      if (!params?.research) return [lead("Busy Ltd", status)];
      return params.research === (status === "COMPLETED" ? "finished" : "active") ? [lead("Busy Ltd", status)] : [];
    });
    const qc = renderPage(<LeadHistoryPage />);
    const table = within(await screen.findByRole("table", { name: "All Tasks" }));
    expect(table.getByText("RUNNING")).toBeInTheDocument();
    status = "COMPLETED";
    await qc.refetchQueries({ queryKey: ["leads", "active"] });
    expect(await within(screen.getByRole("table", { name: "All Tasks" })).findByText("Completed")).toBeInTheDocument();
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

  it("saves the finished report under the standardized company filename", async () => {
    vi.spyOn(api, "getResearchJob").mockResolvedValue(job("COMPLETED"));
    const pdf = new Blob(["pdf"]);
    const download = vi.spyOn(api, "downloadReportBlob").mockResolvedValue(pdf);
    const save = vi.spyOn(files, "saveFile").mockImplementation(() => {});
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: /Export Report/i }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Download PDF/i }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(pdf, "Acme_Sons_Ltd_Intelligence_Report_2026-12-16.pdf"));
    expect(download).toHaveBeenCalledWith("job-1", "pdf");
  });

  it("supports Word (.docx) export for partial reports and prevents duplicate clicks", async () => {
    vi.spyOn(api, "getResearchJob").mockResolvedValue(job("PARTIAL"));
    let resolveBlob!: (b: Blob) => void;
    const download = vi.spyOn(api, "downloadReportBlob").mockImplementation(
      () => new Promise<Blob>((resolve) => { resolveBlob = resolve; })
    );
    const save = vi.spyOn(files, "saveFile").mockImplementation(() => {});
    renderPanel();
    fireEvent.click(await screen.findByRole("button", { name: /Export Report/i }));
    expect(screen.getByText("Partial Research Report")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: /Download Word/i }));
    expect(screen.getByRole("button", { name: /Exporting/i })).toBeDisabled();
    expect(download).toHaveBeenCalledTimes(1);
    expect(download).toHaveBeenCalledWith("job-1", "docx");
    resolveBlob(new Blob(["docx"]));
    await waitFor(() => expect(save).toHaveBeenCalledWith(expect.any(Blob), "Acme_Sons_Ltd_Intelligence_Report_2026-12-16.docx"));
  });

  it("is not offered when research failed", async () => {
    vi.spyOn(api, "getResearchJob").mockResolvedValue(job("FAILED"));
    renderPanel();
    expect(await screen.findByRole("button", { name: "Retry Job" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Export Report/i })).not.toBeInTheDocument();
  });
});

describe("History Delete All", () => {
  it("confirms and deletes all history leads", async () => {
    let cleared = false;
    vi.spyOn(api, "listLeads").mockImplementation(async () =>
      cleared ? [] : [lead("Done Ltd", "COMPLETED"), lead("Broken Ltd", "FAILED")],
    );
    const deleteAllSpy = vi.spyOn(api, "deleteAllLeads").mockImplementation(async () => {
      cleared = true;
      return { deleted: true, deleted_lead_count: 2, deleted_job_count: 2, deleted_company_count: 2 };
    });

    renderPage(<LeadHistoryPage />);
    const delBtn = await screen.findByRole("button", { name: "Delete All" });
    fireEvent.click(delBtn);
    expect(screen.getByRole("heading", { name: "Delete All History" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm Delete All" }));

    await waitFor(() => expect(deleteAllSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Deleted 2 lead(s) from history.")).toBeInTheDocument();
  });
});
