import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { leadsQuery, useActiveLeads } from "../lib/leadsQuery";
import { LeadsSection } from "../components/LeadsSection";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import { useRemoveLead } from "../components/useRemoveLead";

/** Leads whose research has ended. Leads in progress are on LeadsPage. */
export const LeadHistoryPage: React.FC = () => {
  const [searchText, setSearchText] = useState("");
  const [q, setQ] = useState("");
  const [tierFilter, setTierFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [failedPage, setFailedPage] = useState(0);
  const [finishedPage, setFinishedPage] = useState(0);
  const [expandedJobId, setExpandedJobId] = useState<string | null>(null);
  const removal = useRemoveLead((lead) => {
    if (lead.latest_job_id === expandedJobId) setExpandedJobId(null);
  });

  const filters = { q, tier: tierFilter, status: statusFilter };
  useActiveLeads(); // brings leads in here as their research ends
  const finished = useQuery({ ...leadsQuery("finished", filters, finishedPage), placeholderData: keepPreviousData });
  const failed = useQuery({ ...leadsQuery("failed", filters, failedPage), placeholderData: keepPreviousData });
  const finishedLeads = finished.data || [];
  const failedLeads = failed.data || [];
  const hasFilters = Boolean(q || tierFilter || statusFilter);
  const nothingToShow =
    finished.isSuccess && failed.isSuccess && finishedLeads.length + failedLeads.length === 0 && finishedPage + failedPage === 0;

  const resetPages = () => {
    setFinishedPage(0);
    setFailedPage(0);
  };

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(searchText);
      setFinishedPage(0);
      setFailedPage(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchText]);

  // An open report stays on screen when its lead is on neither page of the lists, e.g. after changing a filter.
  const pinnedJobId =
    expandedJobId && ![...finishedLeads, ...failedLeads].some((lead) => lead.latest_job_id === expandedJobId)
      ? expandedJobId
      : null;
  const rowProps = {
    expandedJobId,
    pinnedJobId,
    onToggle: setExpandedJobId,
    onRemove: removal.askToRemove,
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Completed & Failed History</h1>
        <p className="text-sm text-slate-500">Leads whose research has ended. Expand a company row to see its report, or to retry a failed one.</p>
      </div>

      {removal.notice}

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-0 basis-full sm:flex-1 sm:basis-64">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            aria-label="Search leads"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Search company, website, or industry..."
            className="w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 py-2 text-sm"
          />
        </div>
        <select
          aria-label="Filter by triage tier"
          value={tierFilter}
          onChange={(e) => { setTierFilter(e.target.value); resetPages(); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All Triage Tiers</option>
          <option value="LOW">Low</option>
          <option value="MEDIUM">Medium</option>
          <option value="HIGH">High</option>
        </select>
        <select
          aria-label="Filter by lead status"
          value={statusFilter}
          onChange={(e) => { setStatusFilter(e.target.value); resetPages(); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All Statuses</option>
          <option value="COMPLETED">Completed</option>
          <option value="NEEDS_REVIEW">Needs Review</option>
          <option value="APPROVED">Approved</option>
          <option value="REJECTED">Rejected</option>
          <option value="FAILED">Failed</option>
        </select>
      </div>

      {pinnedJobId && (
        <div className="rounded-xl border border-indigo-200 bg-slate-50/70 p-5 shadow-xs">
          <ResearchProgressPanel jobId={pinnedJobId} onNotFound={() => setExpandedJobId(null)} />
        </div>
      )}

      {nothingToShow ? (
        <div className="rounded-xl border border-slate-200 bg-white p-10 text-center shadow-xs">
          <Search className="mx-auto mb-3 h-7 w-7 text-indigo-500" />
          <h2 className="text-base font-semibold text-slate-900">{hasFilters ? "No leads matched your filters." : "No finished research yet"}</h2>
          <p className="mt-2 text-sm text-slate-500">{hasFilters ? "Try a different search or clear your filters." : "Leads appear here when their research completes or fails."}</p>
          {hasFilters ? (
            <button type="button" onClick={() => { setSearchText(""); setTierFilter(""); setStatusFilter(""); resetPages(); }} className="mt-4 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-indigo-700">Clear filters</button>
          ) : (
            <Link to="/leads" className="mt-4 inline-block rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-indigo-700">Go to Leads & Research</Link>
          )}
        </div>
      ) : (
        <>
          <LeadsSection
            title="Completed Leads"
            description="Research finished and the report is ready. Partial means some checks failed or found too little evidence."
            emptyText={hasFilters ? "No matching leads here." : "No completed leads yet. They appear here when research finishes."}
            leads={finishedLeads}
            isLoading={finished.isLoading}
            error={finished.error}
            page={finishedPage}
            onPageChange={setFinishedPage}
            {...rowProps}
          />
          <LeadsSection
            title="Failed Leads"
            description="Research that failed or was cancelled. Expand a row to see why or retry it."
            emptyText={hasFilters ? "No matching leads here." : "No failed leads."}
            leads={failedLeads}
            isLoading={failed.isLoading}
            error={failed.error}
            page={failedPage}
            onPageChange={setFailedPage}
            {...rowProps}
          />
        </>
      )}

      {removal.dialog}
    </div>
  );
};
