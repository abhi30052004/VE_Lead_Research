import React, { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ExternalLink, Search } from "lucide-react";
import { api } from "../lib/api";

export const EvidenceExplorerPage: React.FC = () => {
  const { jobId: routeJobId } = useParams();
  const [selectedJobId, setSelectedJobId] = useState(routeJobId || "");
  const [searchTerm, setSearchTerm] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [excludeDuplicates, setExcludeDuplicates] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchTerm), 250);
    return () => window.clearTimeout(timer);
  }, [searchTerm]);

  const stats = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: ({ signal }) => api.getDashboardStats({ signal }),
    retry: false,
  });

  const activeJobId = routeJobId || selectedJobId || stats.data?.recent_research?.[0]?.job_id || "";

  const evidenceQuery = useQuery({
    queryKey: ["job-evidence", activeJobId, debouncedSearch, statusFilter, excludeDuplicates],
    queryFn: ({ signal }) =>
      api.getJobEvidence(
        activeJobId,
        {
          q: debouncedSearch || undefined,
          verification_status: statusFilter || undefined,
          exclude_duplicates: excludeDuplicates,
        },
        { signal }
      ),
    enabled: Boolean(activeJobId),
    placeholderData: keepPreviousData,
  });

  const claimsQuery = useQuery({
    queryKey: ["job-claims", activeJobId],
    queryFn: ({ signal }) => api.getJobClaims(activeJobId, { signal }),
    enabled: Boolean(activeJobId),
    placeholderData: keepPreviousData,
    retry: false,
  });

  if (stats.isLoading && !activeJobId) {
    return (
      <div role="status" aria-label="Loading evidence explorer" className="space-y-4">
        <div className="h-10 w-64 animate-pulse rounded-lg bg-slate-200" />
        <div className="h-32 animate-pulse rounded-xl bg-slate-100" />
      </div>
    );
  }

  const recentJobs = stats.data?.recent_research || [];
  const evidence = evidenceQuery.data || [];
  const claims = claimsQuery.data || [];

  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Evidence Explorer</h1>
          <p className="text-sm text-slate-500">
            Inspect collected sources, authority scores, deduplication status, and verified claims.
          </p>
        </div>
        {recentJobs.length > 0 && (
          <select
            aria-label="Select research job"
            value={activeJobId}
            onChange={(e) => setSelectedJobId(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800"
          >
            {recentJobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {j.company_name} ({j.status})
              </option>
            ))}
          </select>
        )}
      </div>

      {!activeJobId ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
          No research jobs available yet. Submit a lead to inspect collected evidence.
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-4">
            <div className="relative min-w-[220px] flex-1">
              <Search className="pointer-events-none absolute top-2.5 left-3 h-4 w-4 text-slate-400" />
              <input
                type="search"
                aria-label="Search evidence"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Search title, summary, or excerpt..."
                className="w-full rounded-lg border border-slate-300 py-2 pr-3 pl-9 text-sm"
              />
            </div>
            <select
              aria-label="Filter by verification status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">All statuses</option>
              <option value="VERIFIED">VERIFIED</option>
              <option value="PARTIALLY_VERIFIED">PARTIALLY_VERIFIED</option>
              <option value="UNVERIFIED">UNVERIFIED</option>
            </select>
            <label className="flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={excludeDuplicates}
                onChange={(e) => setExcludeDuplicates(e.target.checked)}
                className="rounded border-slate-300"
              />
              Hide syndicated duplicates
            </label>
          </div>

          {evidenceQuery.isLoading ? (
            <div role="status" aria-label="Loading evidence items" className="space-y-3">
              {[0, 1, 2].map((idx) => (
                <div key={idx} className="h-24 animate-pulse rounded-xl bg-slate-100" />
              ))}
            </div>
          ) : evidenceQuery.isError ? (
            <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
              Failed to load evidence: {(evidenceQuery.error as Error).message}
            </div>
          ) : evidence.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
              No evidence records matched your filters.
            </div>
          ) : (
            <div className="space-y-3">
              {evidence.map((ev) => (
                <article key={ev.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-sm font-semibold text-slate-900">{ev.title}</h2>
                        <span className="rounded bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-700">
                          {ev.verification_status}
                        </span>
                        <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-700">
                          {ev.agent} · {ev.source_type}
                        </span>
                        {ev.is_syndicated_duplicate && (
                          <span className="rounded bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                            Syndicated Duplicate
                          </span>
                        )}
                        {ev.is_stale && (
                          <span className="rounded bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700">
                            Stale (&gt;730d)
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-xs text-slate-600">{ev.excerpt || ev.summary}</p>
                      <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
                        <a
                          href={ev.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-indigo-600 hover:underline"
                        >
                          <ExternalLink className="h-3 w-3" />
                          {ev.normalized_url || ev.url}
                        </a>
                        <span>Retrieved: {new Date(ev.retrieved_at).toLocaleString()}</span>
                        {ev.authority_rank !== undefined && <span>Authority: {Math.round(ev.authority_rank * 100)}%</span>}
                        {ev.entity_relevance_score !== undefined && (
                          <span>Entity Relevance: {Math.round(ev.entity_relevance_score * 100)}%</span>
                        )}
                      </div>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}

          {claims.length > 0 && (
            <section className="rounded-xl border border-slate-200 bg-white p-5">
              <h2 className="mb-3 text-base font-semibold text-slate-900">Validated Claims ({claims.length})</h2>
              <div className="space-y-2">
                {claims.map((c) => (
                  <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50 p-3 text-xs">
                    <div>
                      <span className="font-semibold text-slate-900">{c.claim_text}</span>
                      {c.validation_notes && <div className="text-slate-500">{c.validation_notes}</div>}
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="rounded bg-slate-200 px-2 py-0.5 font-medium text-slate-700">
                        {c.independent_source_count} independent source(s)
                      </span>
                      <span className="rounded bg-indigo-50 px-2 py-0.5 font-semibold text-indigo-700">
                        {c.verification_status}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
};
