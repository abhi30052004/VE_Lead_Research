import React from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, ThumbsDown, ThumbsUp } from "lucide-react";
import { api } from "../lib/api";
import { CompanyReport } from "../components/CompanyReport";
import { ExportReportMenu } from "../components/ExportReportMenu";
import { TriageBadge } from "../components/TriageBadge";

const ACTIVE_JOB_STATUSES = new Set(["QUEUED", "DISPATCHED", "RUNNING", "RETRYING"]);

export const CompanyIntelligencePage: React.FC = () => {
  const { companyId = "" } = useParams();
  const qc = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedJobId = searchParams.get("job_id") || undefined;
  const intelligence = useQuery({
    queryKey: ["company-intel", companyId, selectedJobId],
    queryFn: ({ signal }) => api.getCompanyIntelligence(companyId, selectedJobId, { signal }),
    enabled: Boolean(companyId),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => {
      const status = query.state.data?.job?.status;
      return status && ACTIVE_JOB_STATUSES.has(status) ? 2500 : false;
    },
  });
  const history = useQuery({
    queryKey: ["company-history", companyId],
    queryFn: ({ signal }) => api.getCompanyHistory(companyId, { signal }),
    enabled: Boolean(companyId),
  });
  const start = useMutation({
    mutationFn: () => api.startResearch(companyId, "standard"),
    onSuccess: ({ job_id }) => {
      setSearchParams({ job_id });
      void qc.invalidateQueries({ queryKey: ["company-intel", companyId] });
      void qc.invalidateQueries({ queryKey: ["company-history", companyId] });
    },
  });
  const feedback = useMutation({
    mutationFn: ({ jobId, correct }: { jobId: string; correct: boolean }) =>
      api.submitFeedback(jobId, { verdict_correct: correct, reason: correct ? "Confirmed by sales" : "Flagged by sales" }),
  });

  if (intelligence.isLoading) {
    return (
      <div role="status" aria-label="Loading company intelligence" className="space-y-4 rounded-xl border border-slate-200 bg-white p-6">
        <div className="h-7 w-64 animate-pulse rounded bg-slate-200" />
        <div className="h-44 animate-pulse rounded-lg bg-slate-100" />
      </div>
    );
  }
  if (intelligence.error) return <p role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{intelligence.error.message}</p>;
  if (!intelligence.data) return null;

  const { company, job, report } = intelligence.data;
  const finalized = job?.status === "COMPLETED" || job?.status === "PARTIAL";
  const actionError = start.error || feedback.error;
  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-slate-900">Company Intelligence Report</h1>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {job && <Link className="rounded-lg border border-slate-300 px-3 py-2" to={`/leads?job_id=${job.id}`}>Research progress</Link>}
          {finalized && job && (
            <ExportReportMenu
              jobId={job.id}
              companyName={company.name}
              researchDate={report?.research_metadata?.research_date || job.completed_at || report?.generated_at}
              isPartial={job.status === "PARTIAL"}
              variant="secondary"
            />
          )}
          <button type="button" disabled={start.isPending} onClick={() => start.mutate()}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 font-semibold text-white disabled:opacity-50">
            <RefreshCw className="h-3.5 w-3.5" /> Research again
          </button>
        </div>
      </div>
      {actionError && <p role="alert" className="rounded-xl bg-rose-50 p-3 text-sm text-rose-700">{actionError.message}</p>}
      {report ? <CompanyReport report={report} /> : (
        <div className="rounded-xl border border-slate-200 bg-white p-5">
          <h2 className="text-lg font-semibold">{company.name}</h2>
          <p className="text-sm text-slate-600">A research report is not available yet.</p>
        </div>
      )}
      {report?.triage && job && (
        <section className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-4">
          <h2 className="text-sm font-semibold">Decision feedback</h2>
          <button type="button" disabled={feedback.isPending} onClick={() => feedback.mutate({ jobId: job.id, correct: true })}
            className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-2.5 py-1.5 text-xs text-emerald-800">
            <ThumbsUp className="h-3.5 w-3.5" /> Verdict correct
          </button>
          <button type="button" disabled={feedback.isPending} onClick={() => feedback.mutate({ jobId: job.id, correct: false })}
            className="inline-flex items-center gap-1 rounded-lg bg-rose-50 px-2.5 py-1.5 text-xs text-rose-800">
            <ThumbsDown className="h-3.5 w-3.5" /> Verdict wrong
          </button>
          {feedback.isSuccess && <p role="status" className="text-xs text-slate-600">Feedback recorded.</p>}
        </section>
      )}
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="mb-2 text-base font-semibold">Research history</h2>
        {history.isLoading && <p role="status" className="text-sm text-slate-600">Loading history…</p>}
        {history.error && <p role="alert" className="text-sm text-rose-700">{history.error.message}</p>}
        {history.data?.length === 0 && <p className="text-sm text-slate-600">No historical runs found.</p>}
        <ul className="divide-y divide-slate-100">
          {history.data?.map((run) => (
            <li key={run.job_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <span>{run.status} · {new Date(run.created_at).toLocaleString()}</span>
              <div className="flex flex-wrap items-center gap-2">
                <TriageBadge tier={run.triage_tier} action={run.triage_action} />
                <button type="button" onClick={() => { feedback.reset(); setSearchParams({ job_id: run.job_id }); }}
                  className="rounded-lg border border-slate-200 px-2.5 py-1 text-indigo-700">View report</button>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
};
