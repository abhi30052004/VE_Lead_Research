import React, { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ShieldAlert } from "lucide-react";
import { api, ReviewQueueItem } from "../lib/api";
import { PageLoader } from "../components/PageLoader";
import { TriageBadge } from "../components/TriageBadge";

export const ReviewQueuePage: React.FC = () => {
  const qc = useQueryClient();
  const [queueFilter, setQueueFilter] = useState("");
  const [overrideTarget, setOverrideTarget] = useState<ReviewQueueItem | null>(null);
  const [overrideTier, setOverrideTier] = useState<"LOW" | "MEDIUM" | "HIGH">("LOW");
  const overrideAction = ({ LOW: "PROCEED", MEDIUM: "REVIEW", HIGH: "ESCALATE" } as const)[overrideTier];
  const [reason, setReason] = useState("");

  const queryParams =
    queueFilter === "HIGH" || queueFilter === "MEDIUM"
      ? { tier: queueFilter }
      : queueFilter === "INSUFFICIENT"
      ? { insufficient_data: true }
      : queueFilter === "PARTIAL"
      ? { job_status: "PARTIAL" }
      : undefined;

  const { data: items = [], isLoading, isError, error } = useQuery({
    queryKey: ["review-queue", queueFilter],
    queryFn: () => api.getReviewQueue(queryParams),
  });

  const reviewMutation = useMutation({
    mutationFn: (vars: { jobId: string; decision: "CONFIRM" | "OVERRIDE"; tier?: "LOW" | "MEDIUM" | "HIGH"; action?: "PROCEED" | "REVIEW" | "ESCALATE"; reason: string }) =>
      api.reviewTriage(vars.jobId, {
        decision: vars.decision,
        tier: vars.tier,
        action: vars.action,
        reason: vars.reason,
      }),
    onSuccess: () => {
      setOverrideTarget(null);
      setReason("");
      qc.invalidateQueries({ queryKey: ["review-queue"] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
      qc.invalidateQueries({ queryKey: ["company-intel"] });
      qc.invalidateQueries({ queryKey: ["json-report"] });
    },
  });

  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Human Review Queue</h1>
          <p className="text-sm text-slate-500">Medium, High-risk, Partial research, and Insufficient-data leads requiring human review.</p>
        </div>
        <select
          aria-label="Filter review queue"
          value={queueFilter}
          onChange={(e) => setQueueFilter(e.target.value)}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All Queue Items</option>
          <option value="HIGH">High Risk (Escalate)</option>
          <option value="MEDIUM">Medium Risk (Review)</option>
          <option value="PARTIAL">Partial Research</option>
          <option value="INSUFFICIENT">Insufficient Evidence</option>
        </select>
      </div>

      {reviewMutation.isError && (
        <div className="rounded-xl bg-rose-50 p-3 text-sm text-rose-700">
          Review action failed: {(reviewMutation.error as Error).message}
        </div>
      )}

      {isLoading ? (
        <PageLoader label="Loading review queue..." />
      ) : isError ? (
        <div className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{(error as Error).message}</div>
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Review queue is empty.
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <div key={item.job_id} className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="space-y-1">
                <div className="flex items-center gap-2.5">
                  <Link to={`/companies/${item.company_id}?job_id=${item.job_id}`} className="text-base font-semibold text-slate-900 hover:text-indigo-600">
                    {item.company_name}
                  </Link>
                  <TriageBadge tier={item.tier} action={item.action} insufficientData={item.insufficient_data} rule={item.rule_fired} />
                </div>
                <div className="text-xs text-slate-500">
                  {item.domain || "No domain"} · {item.country} · Risk: <b>{item.risk ?? "-"}</b> · Identity:{" "}
                  <b>{item.identity_confidence ?? "-"}</b> · Coverage: <b>{item.research_coverage ?? "-"}%</b>
                </div>
                <div className="text-[11px] text-slate-400">
                  Rule: <code>{item.rule_fired}</code> · Decided by: {item.decided_by}
                  {item.override_reason ? ` · Override: ${item.override_reason}` : ""}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Link
                  to={`/companies/${item.company_id}?job_id=${item.job_id}`}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Inspect Evidence
                </Link>
                <button
                  type="button"
                  disabled={reviewMutation.isPending}
                  onClick={() =>
                    reviewMutation.mutate({
                      jobId: item.job_id,
                      decision: "CONFIRM",
                      reason: "Confirmed recommendation after reviewing evidence",
                    })
                  }
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  <Check className="h-3.5 w-3.5" /> Confirm
                </button>
                <button
                  type="button"
                  disabled={reviewMutation.isPending}
                  onClick={() => { setOverrideTier(item.tier); setReason(""); setOverrideTarget(item); }}
                  className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-800 hover:bg-amber-100 disabled:opacity-50"
                >
                  <ShieldAlert className="h-3.5 w-3.5" /> Override
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {overrideTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-xl space-y-4">
            <h3 className="text-base font-semibold">Override Triage for {overrideTarget.company_name}</h3>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-medium">New Tier</label>
                <select
                  value={overrideTier}
                  onChange={(e) => setOverrideTier(e.target.value as "LOW" | "MEDIUM" | "HIGH")}
                  className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                >
                  <option value="LOW">LOW</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="HIGH">HIGH</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium">New Action</label>
                <output className="block rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm">{overrideAction}</output>
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium">Mandatory Audit Reason *</label>
              <textarea
                rows={3}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder="Explain why the automated triage is overridden..."
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setOverrideTarget(null)} className="rounded-lg border px-3 py-1.5 text-sm">
                Cancel
              </button>
              <button
                type="button"
                disabled={reason.trim().length < 3 || reviewMutation.isPending}
                onClick={() =>
                  reviewMutation.mutate({
                    jobId: overrideTarget.job_id,
                    decision: "OVERRIDE",
                    tier: overrideTier,
                    action: overrideAction,
                    reason,
                  })
                }
                className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-sm font-semibold text-white disabled:opacity-50"
              >
                Save Override
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
