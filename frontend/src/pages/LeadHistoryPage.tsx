import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { leadsQuery, type LeadQueryGroup, useActiveLeads } from "../lib/leadsQuery";
import { LeadsSection } from "../components/LeadsSection";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import { useRemoveLead } from "../components/useRemoveLead";

const TASK_GROUP_OPTIONS: { value: LeadQueryGroup; label: string }[] = [
  { value: "all", label: "All" },
  { value: "finished", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "active", label: "In Progress" },
];

/** Unified history of all lead research tasks (completed, failed, and in progress). */
export const LeadHistoryPage: React.FC = () => {
  const [searchText, setSearchText] = useState("");
  const [q, setQ] = useState("");
  const [groupFilter, setGroupFilter] = useState<LeadQueryGroup>("all");
  const [page, setPage] = useState(0);
  const [expandedJobId, setExpandedJobId] = useState<string | null>(null);
  const removal = useRemoveLead((lead) => {
    if (lead.latest_job_id === expandedJobId) setExpandedJobId(null);
  });

  const filters = { q, tier: "", status: "" };
  useActiveLeads(); // keeps running tasks fresh and invalidates history when a job ends
  const tasks = useQuery({ ...leadsQuery(groupFilter, filters, page), placeholderData: keepPreviousData });
  const leads = tasks.data || [];
  const hasFilters = Boolean(q || groupFilter !== "all");
  const nothingToShow = tasks.isSuccess && leads.length === 0 && page === 0;

  const resetPage = () => setPage(0);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(searchText);
      setPage(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchText]);

  // An open report stays on screen when its lead is not on the current page, e.g. after changing a filter.
  const pinnedJobId =
    expandedJobId && !leads.some((lead) => lead.latest_job_id === expandedJobId)
      ? expandedJobId
      : null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">History</h1>
        <p className="text-sm text-slate-500">
          All lead research tasks — completed, failed, and in progress. Expand any row to view progress, inspect its report, or retry.
        </p>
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
          aria-label="Filter by task state"
          value={groupFilter}
          onChange={(e) => {
            setGroupFilter(e.target.value as LeadQueryGroup);
            resetPage();
          }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          {TASK_GROUP_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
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
          <h2 className="text-base font-semibold text-slate-900">
            {hasFilters ? "No tasks matched your filters." : "No research tasks yet"}
          </h2>
          <p className="mt-2 text-sm text-slate-500">
            {hasFilters
              ? "Try a different search or clear your filters."
              : "Leads appear here as soon as you start research."}
          </p>
          {hasFilters ? (
            <button
              type="button"
              onClick={() => {
                setSearchText("");
                setGroupFilter("all");
                resetPage();
              }}
              className="mt-4 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-indigo-700"
            >
              Clear filters
            </button>
          ) : (
            <Link
              to="/leads"
              className="mt-4 inline-block rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-indigo-700"
            >
              Go to Leads & Research
            </Link>
          )}
        </div>
      ) : (
        <LeadsSection
          title="All Tasks"
          description="Completed, failed, and in-progress research tasks."
          emptyText={hasFilters ? "No matching tasks here." : "No research tasks yet."}
          leads={leads}
          isLoading={tasks.isLoading}
          error={tasks.error}
          page={page}
          onPageChange={setPage}
          expandedJobId={expandedJobId}
          pinnedJobId={pinnedJobId}
          onToggle={setExpandedJobId}
          onRemove={removal.askToRemove}
        />
      )}

      {removal.dialog}
    </div>
  );
};
