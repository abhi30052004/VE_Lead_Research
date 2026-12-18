import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Calendar, History, Plus, Search, Trash2 } from "lucide-react";
import { api } from "../lib/api";
import { leadsQuery, type LeadQueryGroup, useActiveLeads } from "../lib/leadsQuery";
import { LeadsSection } from "../components/LeadsSection";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import { MaterialSelect } from "../components/MaterialSelect";
import { Dialog } from "../components/Dialog";
import { useRemoveLead } from "../components/useRemoveLead";

const TASK_GROUP_OPTIONS: { value: LeadQueryGroup; label: string }[] = [
  { value: "all", label: "All Status" },
  { value: "finished", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "active", label: "In Progress" },
];

type TimeRangeFilter = "all" | "24h" | "7d" | "30d";

const TIME_RANGE_OPTIONS: { value: TimeRangeFilter; label: string; ms: number }[] = [
  { value: "all", label: "All Time", ms: 0 },
  { value: "24h", label: "Last 24 hours", ms: 24 * 60 * 60 * 1000 },
  { value: "7d", label: "Last 7 days", ms: 7 * 24 * 60 * 60 * 1000 },
  { value: "30d", label: "Last 30 days", ms: 30 * 24 * 60 * 60 * 1000 },
];

/** Unified history of all lead research tasks (completed, failed, and in progress). */
export const LeadHistoryPage: React.FC = () => {
  const [searchText, setSearchText] = useState("");
  const [q, setQ] = useState("");
  const [groupFilter, setGroupFilter] = useState<LeadQueryGroup>("all");
  const [timeFilter, setTimeFilter] = useState<TimeRangeFilter>("all");
  const [page, setPage] = useState(0);
  const qc = useQueryClient();
  const [expandedJobId, setExpandedJobId] = useState<string | null>(null);
  const [confirmDeleteAll, setConfirmDeleteAll] = useState(false);
  const [deleteAllNotice, setDeleteAllNotice] = useState<string | null>(null);
  const removal = useRemoveLead((lead) => {
    if (lead.latest_job_id === expandedJobId) setExpandedJobId(null);
  });

  const deleteAllMutation = useMutation({
    mutationFn: () => api.deleteAllLeads(),
    onSuccess: (res) => {
      setConfirmDeleteAll(false);
      setExpandedJobId(null);
      setPage(0);
      try {
        window.localStorage.removeItem("ve_last_research_job_id");
      } catch {
        // Ignore storage errors.
      }
      setDeleteAllNotice(
        res.deleted_lead_count > 0
          ? `Deleted ${res.deleted_lead_count} lead(s) from history.`
          : "History is already empty.",
      );
      for (const key of ["leads", "dashboard-stats", "companies", "company-intel", "research-job", "json-report"]) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  const filters = { q, tier: "", status: "" };
  useActiveLeads(); // keeps running tasks fresh and invalidates history when a job ends
  const tasks = useQuery({ ...leadsQuery(groupFilter, filters, page), placeholderData: keepPreviousData });
  const rawLeads = tasks.data || [];

  const leads = useMemo(() => {
    if (timeFilter === "all") return rawLeads;
    const windowMs = TIME_RANGE_OPTIONS.find((opt) => opt.value === timeFilter)?.ms ?? 0;
    if (!windowMs) return rawLeads;
    const cutoff = Date.now() - windowMs;
    return rawLeads.filter((lead) => {
      const ts = Date.parse(lead.created_at);
      return Number.isNaN(ts) ? true : ts >= cutoff;
    });
  }, [rawLeads, timeFilter]);

  const hasFilters = Boolean(q || groupFilter !== "all" || timeFilter !== "all");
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
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3.5">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-indigo-100 bg-indigo-50 text-indigo-600 shadow-2xs">
            <History className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-2xl font-semibold text-slate-900">History</h1>
            <p className="text-sm text-slate-500">
              All lead research tasks — completed, failed, and in progress. Expand any row to view progress, inspect its report, or retry.
            </p>
          </div>
        </div>
        {(rawLeads.length > 0 || page > 0) && (
          <button
            type="button"
            onClick={() => {
              deleteAllMutation.reset();
              setConfirmDeleteAll(true);
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs font-semibold text-rose-700 transition hover:bg-rose-100"
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Delete All</span>
          </button>
        )}
      </div>

      {removal.notice}
      {deleteAllNotice && (
        <div role="status" className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-100 p-4 text-sm text-slate-800">
          <span>{deleteAllNotice}</span>
          <button type="button" onClick={() => setDeleteAllNotice(null)} className="text-xs font-medium text-slate-600 hover:text-slate-900">
            Dismiss
          </button>
        </div>
      )}

      {/* Search & Filter Bar */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-0 basis-full sm:flex-1 sm:basis-64">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" aria-hidden="true" />
          <input
            aria-label="Search leads"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Search company, website, or industry..."
            className="w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 py-2 text-sm text-slate-900"
          />
        </div>
        <MaterialSelect
          aria-label="Filter by task state"
          value={groupFilter}
          onChange={(val) => {
            setGroupFilter(val as LeadQueryGroup);
            resetPage();
          }}
          options={TASK_GROUP_OPTIONS}
          className="min-w-[11rem]"
        />
      </div>

      {pinnedJobId && (
        <div className="rounded-xl border border-indigo-200 bg-slate-50/70 p-5 shadow-xs">
          <ResearchProgressPanel jobId={pinnedJobId} onNotFound={() => setExpandedJobId(null)} />
        </div>
      )}

      {nothingToShow ? (
        <div className="relative overflow-hidden rounded-2xl border border-slate-200/90 bg-white px-6 py-14 text-center shadow-xs">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -left-24 -top-24 h-64 w-64 rounded-full bg-indigo-100/50 blur-2xl"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-24 -right-24 h-64 w-64 rounded-full bg-violet-100/50 blur-2xl"
          />

          <div className="relative z-10 mx-auto flex max-w-md flex-col items-center">
            <svg viewBox="0 0 120 92" className="mb-4 h-24 w-28" aria-hidden="true">
              <ellipse cx="58" cy="82" rx="38" ry="6" fill="#eef2ff" />
              <rect x="26" y="24" width="38" height="44" rx="6" fill="#e0e7ff" stroke="#a5b4fc" strokeWidth="1.5" />
              <rect x="38" y="14" width="44" height="54" rx="7" fill="#f8fafc" stroke="#a5b4fc" strokeWidth="1.5" />
              <circle cx="48" cy="27" r="3" fill="#c7d2fe" />
              <line x1="55" y1="27" x2="73" y2="27" stroke="#cbd5e1" strokeWidth="2.5" strokeLinecap="round" />
              <circle cx="48" cy="39" r="3" fill="#c7d2fe" />
              <line x1="55" y1="39" x2="73" y2="39" stroke="#cbd5e1" strokeWidth="2.5" strokeLinecap="round" />
              <circle cx="48" cy="51" r="3" fill="#c7d2fe" />
              <line x1="55" y1="51" x2="68" y2="51" stroke="#e2e8f0" strokeWidth="2.5" strokeLinecap="round" />
              <circle cx="78" cy="48" r="15" fill="#ffffff" fillOpacity="0.88" stroke="#6366f1" strokeWidth="3" />
              <line x1="89" y1="59" x2="98" y2="68" stroke="#6366f1" strokeWidth="4" strokeLinecap="round" />
              <line x1="95" y1="20" x2="100" y2="15" stroke="#4f46e5" strokeWidth="2" strokeLinecap="round" />
              <line x1="100" y1="26" x2="106" y2="24" stroke="#4f46e5" strokeWidth="2" strokeLinecap="round" />
              <line x1="90" y1="17" x2="92" y2="11" stroke="#4f46e5" strokeWidth="2" strokeLinecap="round" />
            </svg>

            <h2 className="text-lg font-semibold text-slate-900">
              {hasFilters ? "No tasks matched your filters." : "No research tasks yet"}
            </h2>
            <p className="mt-1.5 text-sm text-slate-500">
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
                  setTimeFilter("all");
                  resetPage();
                }}
                className="mt-5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-indigo-700 shadow-2xs transition hover:bg-slate-50"
              >
                Clear filters
              </button>
            ) : (
              <Link
                to="/leads"
                className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
                <span>Go to Leads &amp; Research</span>
              </Link>
            )}
          </div>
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
      {confirmDeleteAll && (
        <Dialog titleId="delete-all-leads-dialog-title" onClose={() => { if (!deleteAllMutation.isPending) setConfirmDeleteAll(false); }}>
          <div className="space-y-4">
            <h2 id="delete-all-leads-dialog-title" className="text-base font-semibold text-slate-900">
              Delete All History
            </h2>
            <p className="text-sm text-slate-600">
              Delete all leads and their associated research jobs from your history? This action cannot be undone.
            </p>
            {deleteAllMutation.isError && (
              <div role="alert" className="rounded-lg bg-rose-50 p-3 text-xs text-rose-700">
                {(deleteAllMutation.error as Error).message}
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={deleteAllMutation.isPending}
                onClick={() => setConfirmDeleteAll(false)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleteAllMutation.isPending}
                onClick={() => deleteAllMutation.mutate()}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
              >
                {deleteAllMutation.isPending ? "Deleting..." : "Confirm Delete All"}
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
};
