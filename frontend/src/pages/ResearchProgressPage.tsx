import React from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Square } from "lucide-react";
import { api, TERMINAL_JOB_STATUSES } from "../lib/api";
import { PageLoader } from "../components/PageLoader";
import { CompanyReport } from "../components/CompanyReport";

export const ResearchProgressPage: React.FC = () => {
  const { jobId: routeJobId } = useParams();
  const qc = useQueryClient();
  const { data: stats, isLoading: isLoadingStats, error: statsError } = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: api.getDashboardStats,
    enabled: !routeJobId,
  });

  const activeJobId = routeJobId || stats?.recent_research?.[0]?.job_id || "";

  const { data: job, isLoading, isError, error } = useQuery({
    queryKey: ["research-job", activeJobId],
    queryFn: () => api.getResearchJob(activeJobId),
    enabled: Boolean(activeJobId),
    // Stop polling automatically once a terminal state is reached
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      if (st && TERMINAL_JOB_STATUSES.has(st)) return false;
      return 2000;
    },
  });

  const retryMutation = useMutation({
    mutationFn: () => api.retryResearchJob(activeJobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research-job", activeJobId] }),
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelResearchJob(activeJobId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research-job", activeJobId] }),
  });

  if (!activeJobId) {
    if (isLoadingStats) return <PageLoader label="Loading research jobs..." />;
    if (statsError) return <div role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{statsError.message}</div>;
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        No research jobs available yet. Create a lead to monitor live progress.
      </div>
    );
  }

  if (isLoading) return <PageLoader label="Loading research job progress..." />;
  if (isError) return <div className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{(error as Error).message}</div>;
  if (!job) return null;

  const isTerminal = TERMINAL_JOB_STATUSES.has(job.status);
  const actionError = retryMutation.error || cancelMutation.error;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Research Progress: {job.company_name}</h1>
          {job.retry_count > 0 && <p className="text-xs text-slate-500">Retries: {job.retry_count}</p>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!isTerminal && (
            <button
              type="button"
              onClick={() => cancelMutation.mutate()}
              disabled={cancelMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
            >
              <Square className="h-3.5 w-3.5" /> Cancel
            </button>
          )}
          {isTerminal && (
            <button
              type="button"
              onClick={() => retryMutation.mutate()}
              disabled={retryMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Retry Job
            </button>
          )}
          <Link
            to={`/companies/${job.company_id}?job_id=${job.id}`}
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            Company Intelligence
          </Link>
        </div>
      </div>

      {actionError && <div role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-700">{actionError.message}</div>}

      <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
        <div className="flex items-center justify-between text-sm">
          <span className="font-semibold text-slate-800">
            Status: {job.status} ({job.current_stage})
          </span>
          <span className="font-mono font-bold text-indigo-700">{job.progress_pct}%</span>
        </div>
        <div className="h-3 w-full overflow-hidden rounded-full bg-slate-100">
          <div className="h-full rounded-full bg-indigo-600 transition-all" style={{ width: `${job.progress_pct}%` }} />
        </div>
        {job.error_message && (
          <div className="rounded-lg bg-rose-50 p-3 text-xs text-rose-700">{job.error_message}</div>
        )}
      </div>

      {job.report && <CompanyReport report={job.report} />}

      <details className="rounded-xl border border-slate-200 bg-white p-4" open={!isTerminal}>
        <summary className="cursor-pointer text-sm font-semibold text-slate-900">Research stages</summary>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
        {job.agent_runs.map((run) => (
          <div key={run.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-sm font-semibold text-slate-900">{run.agent.replace(/^A\d_/, "").replaceAll("_", " ").toLowerCase()}</span>
              <span
                className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                  run.status === "COMPLETED"
                    ? "bg-emerald-50 text-emerald-700"
                    : run.status === "FAILED"
                    ? "bg-rose-50 text-rose-700"
                    : "bg-slate-100 text-slate-700"
                }`}
              >
                {run.status}
              </span>
            </div>
            <div className="mt-2 text-xs text-slate-500">
              Attempt {run.attempt}
            </div>
            {run.error && <div className="mt-2 rounded bg-rose-50 p-2 text-xs text-rose-700">{run.error}</div>}
          </div>
        ))}
        </div>
      </details>

    </div>
  );
};
