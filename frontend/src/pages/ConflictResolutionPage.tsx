import React, { useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { api } from "../lib/api";
import { PageLoader } from "../components/PageLoader";

export const ConflictResolutionPage: React.FC = () => {
  const { jobId: routeJobId } = useParams();
  const qc = useQueryClient();
  const [selectedJobId, setSelectedJobId] = useState(routeJobId || "");
  const [reason, setReason] = useState("");
  const [tier, setTier] = useState<"LOW" | "MEDIUM" | "HIGH">("MEDIUM");
  const [action, setAction] = useState<"PROCEED" | "REVIEW" | "ESCALATE">("REVIEW");

  const stats = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: api.getDashboardStats,
    retry: false,
  });

  const activeJobId = routeJobId || selectedJobId || stats.data?.recent_research?.[0]?.job_id || "";

  const conflictsQuery = useQuery({
    queryKey: ["job-conflicts", activeJobId],
    queryFn: () => api.getJobConflicts(activeJobId),
    enabled: Boolean(activeJobId),
  });

  const reviewMutation = useMutation({
    mutationFn: () =>
      api.reviewTriage(activeJobId, {
        decision: "OVERRIDE",
        tier,
        action,
        reason: reason.trim() || "Analyst conflict resolution review.",
      }),
    onSuccess: () => {
      setReason("");
      void qc.invalidateQueries({ queryKey: ["job-conflicts", activeJobId] });
      void qc.invalidateQueries({ queryKey: ["review-queue"] });
    },
  });

  if (stats.isLoading) return <PageLoader label="Loading conflict resolution..." />;
  const recentJobs = stats.data?.recent_research || [];
  const conflicts = conflictsQuery.data || [];

  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Conflict Resolution</h1>
          <p className="text-sm text-slate-500">
            Review cross-source contradictions and record human-in-the-loop triage overrides.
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
          No research jobs available yet.
        </div>
      ) : conflictsQuery.isLoading ? (
        <PageLoader label="Loading conflicts..." />
      ) : conflictsQuery.isError ? (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
          Failed to load conflicts: {(conflictsQuery.error as Error).message}
        </div>
      ) : (
        <>
          {conflicts.length === 0 ? (
            <div className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-5 text-sm text-emerald-800">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              No cross-source conflicts detected for this research job.
            </div>
          ) : (
            <div className="space-y-3">
              {conflicts.map((c) => (
                <div key={c.id} className="rounded-xl border border-slate-200 bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <AlertTriangle className="h-4 w-4 text-amber-600" />
                      <h2 className="text-sm font-semibold text-slate-900">{c.field}</h2>
                      <span className="rounded bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                        {c.severity}
                      </span>
                    </div>
                    <span className="text-xs text-slate-500">Confidence: {Math.round(c.confidence * 100)}%</span>
                  </div>
                  <p className="mt-1 text-xs text-slate-700">{c.description}</p>
                  {c.values.length > 0 && (
                    <div className="mt-2 grid gap-2 sm:grid-cols-2">
                      {c.values.map((v, idx) => (
                        <div key={idx} className="rounded border border-slate-100 bg-slate-50 px-3 py-1.5 text-xs">
                          <span className="font-medium text-slate-500">{v.source}: </span>
                          <span className="text-slate-900">{v.value}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <h2 className="mb-3 text-base font-semibold text-slate-900">Record Review Decision</h2>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (reason.trim().length < 3) return;
                reviewMutation.mutate();
              }}
              className="grid gap-3 sm:grid-cols-3"
            >
              <select
                aria-label="Triage tier"
                value={tier}
                onChange={(e) => setTier(e.target.value as "LOW" | "MEDIUM" | "HIGH")}
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="LOW">LOW</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="HIGH">HIGH</option>
              </select>
              <select
                aria-label="Triage action"
                value={action}
                onChange={(e) => setAction(e.target.value as "PROCEED" | "REVIEW" | "ESCALATE")}
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="PROCEED">PROCEED</option>
                <option value="REVIEW">REVIEW</option>
                <option value="ESCALATE">ESCALATE</option>
              </select>
              <input
                type="text"
                aria-label="Resolution rationale"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Audit reason (min 3 chars)..."
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
                required
              />
              <div className="sm:col-span-3">
                <button
                  type="submit"
                  disabled={reviewMutation.isPending || reason.trim().length < 3}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                >
                  {reviewMutation.isPending ? "Saving..." : "Save Audited Decision"}
                </button>
                {reviewMutation.isSuccess && (
                  <span className="ml-3 text-xs font-medium text-emerald-700">Decision recorded in audit log.</span>
                )}
              </div>
            </form>
          </section>
        </>
      )}
    </div>
  );
};
