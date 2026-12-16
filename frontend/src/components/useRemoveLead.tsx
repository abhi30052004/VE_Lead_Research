import React, { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, LeadItem } from "../lib/api";
import { Dialog } from "./Dialog";

/** Removing a lead: asks first, then shows a notice. Render `notice` and `dialog` on the page. */
export function useRemoveLead(onRemoved: (lead: LeadItem) => void) {
  const qc = useQueryClient();
  const [target, setTarget] = useState<LeadItem | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: (lead: LeadItem) => api.deleteLead(lead.id),
    onSuccess: (_res, lead) => {
      setTarget(null);
      setMessage(`Removed lead "${lead.company_name}".`);
      onRemoved(lead);
      for (const key of ["leads", "dashboard-stats", "companies", "company-intel", "research-job", "json-report"]) {
        void qc.invalidateQueries({ queryKey: [key] });
      }
    },
  });

  const askToRemove = (lead: LeadItem) => {
    mutation.reset();
    setTarget(lead);
  };

  const notice = message && (
    <div role="status" className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-100 p-4 text-sm text-slate-800">
      <span>{message}</span>
      <button type="button" onClick={() => setMessage(null)} className="text-xs font-medium text-slate-600 hover:text-slate-900">
        Dismiss
      </button>
    </div>
  );

  const dialog = target && (
    <Dialog titleId="delete-lead-dialog-title" onClose={() => { if (!mutation.isPending) setTarget(null); }}>
      <div className="space-y-4">
        <h2 id="delete-lead-dialog-title" className="text-base font-semibold text-slate-900">
          Remove Lead
        </h2>
        <p className="text-sm text-slate-600">
          Remove <b>{target.company_name}</b>? This deletes the lead and its associated research job data (if no other leads reference the company). This action cannot be undone.
        </p>
        {mutation.isError && (
          <div role="alert" className="rounded-lg bg-rose-50 p-3 text-xs text-rose-700">
            {(mutation.error as Error).message}
          </div>
        )}
        <div className="flex justify-end gap-2">
          <button
            type="button"
            disabled={mutation.isPending}
            onClick={() => setTarget(null)}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={mutation.isPending}
            onClick={() => mutation.mutate(target)}
            className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
          >
            {mutation.isPending ? "Removing..." : "Confirm Remove"}
          </button>
        </div>
      </div>
    </Dialog>
  );

  return { askToRemove, notice, dialog };
}
