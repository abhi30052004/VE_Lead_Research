import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { api, ApiError, type LeadItem } from "../lib/api";
import { LeadsPage } from "../pages/LeadsPage";

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <LeadsPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
  return qc;
}

function openFormAndSubmit() {
  renderPage();
  fireEvent.click(screen.getByRole("button", { name: "Add Lead" }));
  fireEvent.change(screen.getByLabelText("Company Name *"), { target: { value: "Acme Ltd" } });
  fireEvent.click(screen.getByRole("button", { name: "Create & Start Research" }));
}

describe("Lead submission", () => {
  it("replaces the form with one loader and restores the input if saving fails", async () => {
    vi.spyOn(api, "listLeads").mockResolvedValue([]);
    let fail: (reason: Error) => void = () => {};
    const create = vi.spyOn(api, "createLead").mockImplementation(() => new Promise((_resolve, reject) => { fail = reject; }));

    openFormAndSubmit();

    expect(await screen.findByTestId("brand-loader")).toBeInTheDocument();
    expect(screen.queryByLabelText("Company Name *")).not.toBeInTheDocument();
    expect(screen.queryByText(/Creating lead|Starting Research\.\.\./)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add Lead" })).toBeDisabled();

    await waitFor(() => expect(create).toHaveBeenCalledTimes(1));
    fail(new ApiError(500, "HTTP_500", "Could not save lead"));

    expect(await screen.findByText("Could not save lead")).toBeInTheDocument();
    expect(screen.getByLabelText("Company Name *")).toHaveValue("Acme Ltd");
    expect(screen.queryByTestId("brand-loader")).not.toBeInTheDocument();
  });
});

function lead(name: string, jobStatus: string): LeadItem {
  return {
    id: name, company_id: name, source: "ui", company_name: name, website: null, country: "GB", industry: null,
    status: "RESEARCHING", latest_job_id: `job-${name}`, latest_job_status: jobStatus, triage_tier: null,
    triage_action: null, triage_rule: null, created_at: "2026-12-16T00:00:00Z", updated_at: "2026-12-16T00:00:00Z",
  };
}

describe("Lead sections", () => {
  it("lists finished leads apart from the rest and labels partial results", async () => {
    vi.spyOn(api, "listLeads").mockImplementation(async (params) =>
      params?.research === "finished"
        ? [lead("Done Ltd", "COMPLETED"), lead("Half Ltd", "PARTIAL")]
        : [lead("Busy Ltd", "RUNNING"), lead("Broken Ltd", "FAILED")]
    );
    renderPage();
    const done = within(await screen.findByRole("table", { name: "Completed Leads" }));
    const rest = within(await screen.findByRole("table", { name: "In Progress & Failed" }));
    expect(done.getByText("Completed")).toBeInTheDocument();
    expect(done.getByText("Partial")).toBeInTheDocument();
    expect(done.queryByText("Busy Ltd")).not.toBeInTheDocument();
    expect(rest.getByText("Broken Ltd")).toBeInTheDocument();
    expect(rest.queryByText("Done Ltd")).not.toBeInTheDocument();
  });

  it("moves a lead to Completed Leads once its research finishes", async () => {
    let status = "RUNNING";
    vi.spyOn(api, "listLeads").mockImplementation(async (params) =>
      (params?.research === "finished") === (status === "COMPLETED") ? [lead("Busy Ltd", status)] : []
    );
    const qc = renderPage();
    expect(await screen.findByRole("table", { name: "In Progress & Failed" })).toBeInTheDocument();
    status = "COMPLETED";
    // Only the active list polls; the page must look for the finished lead itself.
    await qc.refetchQueries({ queryKey: ["leads", "open"] });
    const done = within(await screen.findByRole("table", { name: "Completed Leads" }));
    expect(done.getByText("Busy Ltd")).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "In Progress & Failed" })).not.toBeInTheDocument();
  });
});
