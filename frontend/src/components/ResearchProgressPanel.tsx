import React, { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Clock, Download, RotateCcw, Square, XCircle } from "lucide-react";
import { api, ApiError, LeadCreateInput, ResearchJobDetail, TERMINAL_JOB_STATUSES } from "../lib/api";
import { saveFile } from "../lib/saveFile";
import { CompanyReport } from "./CompanyReport";

const PIPELINE_STAGES = [
  { key: "QUEUED", label: "Job Queued" },
  { key: "DISPATCHED", label: "Dispatched to Queue" },
  { key: "ENTITY_RESOLVER", label: "Entity Resolution" },
  { key: "RESEARCH_PLANNER", label: "Research Planning" },
  { key: "A1_WEBSITE", label: "Website & Domain" },
  { key: "A3_REPUTATION", label: "Online Presence & Reputation" },
  { key: "A2_LEGAL", label: "Company Registry" },
  { key: "CURATOR", label: "Source Curation" },
  { key: "A4_BUSINESS", label: "Business Activity" },
  { key: "A7_FINANCIAL", label: "Financial Intelligence" },
  { key: "A8_REGULATORY", label: "News & Regulatory" },
  { key: "CROSS_VERIFIER", label: "Cross-Verification" },
  { key: "A5_RISK", label: "Risk Analysis" },
  { key: "A6_OPPORTUNITY", label: "Business Potential" },
  { key: "SCORING", label: "Scoring & Report" },
] as const;

function formatDuration(seconds?: number): string {
  if (seconds === undefined || seconds === null || Number.isNaN(seconds)) return "-";
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const mins = Math.floor(seconds / 60);
  const rem = Math.round(seconds % 60);
  return `${mins}m ${rem}s`;
}

function getStageState(
  stageKey: string,
  job: ResearchJobDetail
): "completed" | "failed" | "running" | "pending" {
  const run = [...job.agent_runs].reverse().find((r) => r.agent === stageKey);
  if (run) {
    if (run.status === "COMPLETED") return "completed";
    if (run.status === "FAILED") return "failed";
    return TERMINAL_JOB_STATUSES.has(job.status)
      ? job.status === "FAILED"
        ? "failed"
        : "pending"
      : "running";
  }
  if (stageKey === "QUEUED") return "completed";
  if (stageKey === "DISPATCHED") {
    if (job.status === "QUEUED") return "pending";
    return "completed";
  }
  if (job.status === "RUNNING" && job.current_stage.startsWith(stageKey)) return "running";
  if (job.status === "COMPLETED") return "completed";
  return "pending";
}

/** Stands in for a job that is still being saved or has not been read yet. */
function startingJob({ company_name, depth = "standard" }: LeadCreateInput): ResearchJobDetail {
  return {
    id: "",
    company_id: "",
    company_name,
    company_domain: null,
    company_country: "",
    lead_id: null,
    status: "QUEUED",
    depth,
    progress_pct: 0,
    current_stage: "QUEUED",
    retry_count: 0,
    execution_id: "",
    request_id: "",
    error_message: null,
    partial_results: {},
    agent_runs: [],
    scorecard: null,
    triage: null,
    started_at: null,
    completed_at: null,
    created_at: "",
  };
}

interface ResearchProgressPanelProps {
  /** null while the lead is still being saved. */
  jobId: string | null;
  /** The lead just submitted, shown at 0% until the job itself can be read. */
  starting?: LeadCreateInput;
  onNotFound?: () => void;
}

export const ResearchProgressPanel: React.FC<ResearchProgressPanelProps> = ({ jobId, starting, onNotFound }) => {
  const qc = useQueryClient();
  const prevStatusRef = useRef<string | undefined>(undefined);

  const { data: job, isLoading, isError, error, isPlaceholderData: isStarting } = useQuery({
    queryKey: ["research-job", jobId],
    queryFn: ({ signal }) => api.getResearchJob(jobId!, { signal, includeReport: false }),
    enabled: Boolean(jobId),
    placeholderData: starting && startingJob(starting),
    retry: (failureCount, err) =>
      !(err instanceof ApiError && (err.status === 404 || err.status === 401 || err.status === 403)) &&
      failureCount < 2,
    refetchInterval: (query) => {
      const err = query.state.error;
      if (err instanceof ApiError && (err.status === 404 || err.status === 401 || err.status === 403)) return false;
      const st = query.state.data?.status;
      if (st && TERMINAL_JOB_STATUSES.has(st)) return false;
      return 1000;
    },
  });

  // Findings so far take longer to load, so they are read apart from the progress.
  const findings = useQuery({
    queryKey: ["research-job", jobId, "findings", job?.execution_id],
    queryFn: ({ signal }) => api.getResearchJob(jobId!, { signal }),
    enabled: job?.status === "RUNNING",
    refetchInterval: 5000,
  });

  useEffect(() => {
    if (isError && error instanceof ApiError && error.status === 404) {
      onNotFound?.();
    }
  }, [isError, error, onNotFound]);

  useEffect(() => {
    const prev = prevStatusRef.current;
    const next = job?.status;
    prevStatusRef.current = next;
    if (prev && !TERMINAL_JOB_STATUSES.has(prev) && next && TERMINAL_JOB_STATUSES.has(next)) {
      void qc.invalidateQueries({ queryKey: ["leads"], refetchType: "active" });
      void qc.invalidateQueries({ queryKey: ["dashboard-stats"], refetchType: "active" });
    }
  }, [job?.status, qc]);

  const isWaitingInQueue = Boolean(
    job && !isStarting && (job.status === "QUEUED" || job.status === "DISPATCHED" || job.status === "RETRYING")
  );
  const shouldProbeHealth = Boolean(
    isWaitingInQueue &&
      (job?.queue_state === "WAITING_FOR_WORKER" ||
        Boolean(job?.outbox?.last_error) ||
        (job?.elapsed_seconds ?? 0) >= 5)
  );

  const health = useQuery({
    queryKey: ["health-ready"],
    queryFn: ({ signal }) => api.getHealthReady({ signal }),
    enabled: shouldProbeHealth,
    retry: false,
    staleTime: 15_000,
    refetchInterval: shouldProbeHealth ? 12000 : false,
  });

  const retryMutation = useMutation({
    mutationFn: () => api.retryResearchJob(jobId!),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["research-job", jobId] });
      void qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelResearchJob(jobId!),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["research-job", jobId] });
      void qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });

  const downloadMutation = useMutation({
    mutationFn: (_companyName: string) => api.downloadReportBlob(jobId!, "pdf"),
    onSuccess: (pdf, companyName) => saveFile(pdf, `${`${companyName} report`.replace(/[^\p{L}\p{N}]+/gu, "_")}.pdf`),
  });

  if (isLoading) {
    return (
      <div role="status" aria-label="Loading research job progress" className="space-y-3">
        <div className="h-6 w-48 animate-pulse rounded bg-slate-200" />
        <div className="h-24 animate-pulse rounded-xl bg-slate-100" />
      </div>
    );
  }
  if (isError) {
    return (
      <div role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">
        {(error as Error).message}
      </div>
    );
  }
  if (!job) return null;

  const isTerminal = TERMINAL_JOB_STATUSES.has(job.status);
  const report = job.report || (isTerminal ? null : findings.data?.report);
  const staleQueueFailure = job.status === "FAILED" && job.current_stage === "WAITING_FOR_WORKER";
  const displayStage = staleQueueFailure ? "FAILED" : job.current_stage;
  const displayError = staleQueueFailure
    ? job.error_message
        ?.replace(/^Queue dispatch delayed \(/, "Research execution failed (")
        .replace(/ Retained safely for automatic retry\.$/, "")
    : job.error_message;
  const hasFinalReport = job.status === "COMPLETED" || job.status === "PARTIAL";
  const actionError = retryMutation.error || cancelMutation.error || downloadMutation.error;
  const queueDegraded = Boolean(health.data && !health.data.research_ready);

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words text-base font-bold text-slate-900">
            Research Progress: {job.company_name}
          </h3>
          <p className="text-xs text-slate-500">
            Depth: {job.depth} · Retries: {job.retry_count} · Elapsed: {formatDuration(job.elapsed_seconds)}
            {job.updated_at ? ` · Last update: ${new Date(job.updated_at).toLocaleString()}` : ""}
          </p>
        </div>
        {!isStarting && <div className="flex flex-wrap items-center gap-2">
          {!isTerminal && (
            <button
              type="button"
              onClick={() => {
                if (window.confirm(`Cancel research job for ${job.company_name}?`)) {
                  cancelMutation.mutate();
                }
              }}
              disabled={cancelMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
            >
              <Square className="h-3.5 w-3.5" /> Cancel
            </button>
          )}
          {hasFinalReport && (
            <button
              type="button"
              onClick={() => downloadMutation.mutate(job.company_name)}
              disabled={downloadMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" /> {downloadMutation.isPending ? "Preparing PDF…" : "Download PDF"}
            </button>
          )}
          {isTerminal && (
            <button
              type="button"
              onClick={() => retryMutation.mutate()}
              disabled={retryMutation.isPending}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3.5 py-2 text-xs font-semibold disabled:opacity-50 ${
                hasFinalReport
                  ? "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                  : "border-indigo-600 bg-indigo-600 text-white hover:bg-indigo-700"
              }`}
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
        </div>}
      </div>

      {actionError && (
        <div role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-700">
          {actionError.message}
        </div>
      )}

      {isWaitingInQueue && (queueDegraded || job.queue_state === "WAITING_FOR_WORKER" || job.outbox?.last_error) && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div className="space-y-1">
            <div className="font-semibold">
              Research is queued safely. Background processing is temporarily unavailable. The system will retry automatically when the queue service recovers.
            </div>
            {job.outbox && (
              <div>
                Outbox delivery status: <b>{job.outbox.delivery_status}</b> (attempts: {job.outbox.attempts})
                {job.outbox.last_error ? ` — ${job.outbox.last_error}` : ""}
              </div>
            )}
            {health.data && (
              <div>
                Broker: <b>{health.data.broker.detail}</b> · Worker: <b>{health.data.worker.detail}</b>
              </div>
            )}
          </div>
        </div>
      )}

      <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span className="font-semibold text-slate-800">
            Status: {isStarting ? "STARTING" : job.status}
            {displayStage !== job.status ? ` (${displayStage})` : ""}
          </span>
          <span className="font-mono font-bold text-indigo-700">{job.progress_pct}%</span>
        </div>
        <div
          role="progressbar"
          aria-label="Research progress"
          aria-valuenow={job.progress_pct}
          aria-valuemin={0}
          aria-valuemax={100}
          className="h-3 w-full overflow-hidden rounded-full bg-slate-100"
        >
          <div
            className={`h-full rounded-full transition-all ${job.status === "FAILED" ? "bg-rose-600" : "bg-indigo-600"}`}
            style={{ width: `${job.progress_pct}%` }}
          />
        </div>
        <div className="flex flex-wrap gap-4 text-[11px] text-slate-500">
          {!isStarting && <span>Created: {new Date(job.created_at).toLocaleString()}</span>}
          {job.dispatched_at && <span>Dispatched: {new Date(job.dispatched_at).toLocaleString()}</span>}
          {job.started_at && <span>Started: {new Date(job.started_at).toLocaleString()}</span>}
          {job.completed_at && (
            <span>
              {job.status === "FAILED" || job.status === "CANCELLED" ? "Ended" : "Completed"}:{" "}
              {new Date(job.completed_at).toLocaleString()}
            </span>
          )}
        </div>
        {displayError && (
          <div role="alert" className="break-words rounded-lg bg-rose-50 p-3 text-xs text-rose-700">
            {displayError}
            {job.status === "FAILED" && (
              <p className="mt-2 font-medium">
                Research stopped before completion. Retry this job after the underlying issue is resolved.
              </p>
            )}
          </div>
        )}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
        <h4 className="mb-2 text-xs font-semibold text-slate-800">Workflow stage tracker</h4>
        <div className="flex flex-wrap gap-1.5">
          {PIPELINE_STAGES.map((stage) => {
            const st = isStarting ? "pending" : getStageState(stage.key, job);
            return (
              <div
                key={stage.key}
                className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] ${
                  st === "completed"
                    ? "border-emerald-200 bg-emerald-50/60 text-emerald-900"
                    : st === "failed"
                    ? "border-rose-200 bg-rose-50 text-rose-800"
                    : st === "running"
                    ? "border-indigo-200 bg-indigo-50 text-indigo-900"
                    : "border-slate-200 bg-slate-50 text-slate-500"
                }`}
              >
                {st === "completed" ? (
                  <CheckCircle2 className="h-3 w-3 shrink-0 text-emerald-600" />
                ) : st === "failed" ? (
                  <XCircle className="h-3 w-3 shrink-0 text-rose-600" />
                ) : (
                  <Clock className="h-3 w-3 shrink-0" />
                )}
                <span className="font-medium">{stage.label}</span>
              </div>
            );
          })}
        </div>
      </div>

      {report && <CompanyReport report={report} />}

      <details
        className="rounded-xl border border-slate-200 bg-white p-4"
        open={!isTerminal || job.agent_runs.some((r) => r.status === "FAILED")}
      >
        <summary className="cursor-pointer text-sm font-semibold text-slate-900">
          Research stages ({job.agent_runs.length})
        </summary>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
          {job.agent_runs.map((run) => (
            <div key={run.id} className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="flex items-center justify-between">
                <span className="text-sm font-semibold capitalize text-slate-900">
                  {run.agent.replace(/^A\d_/, "").replaceAll("_", " ").toLowerCase()}
                </span>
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
              <div className="mt-2 flex flex-wrap gap-2 text-xs text-slate-500">
                <span>Attempt {run.attempt}</span>
                {run.latency_ms !== null && <span>· {(run.latency_ms / 1000).toFixed(2)}s</span>}
                {run.provider && (
                  <span>
                    · {run.provider}
                    {run.model ? ` (${run.model})` : ""}
                  </span>
                )}
              </div>
              {run.error && (
                <div className="mt-2 rounded bg-rose-50 p-2 text-xs text-rose-700">{run.error}</div>
              )}
            </div>
          ))}
        </div>
      </details>
    </div>
  );
};
