import React from "react";
import { Link } from "react-router-dom";
import { BarChart2, ChevronDown, ChevronUp, SquareActivity, Trash2 } from "lucide-react";
import type { LeadItem } from "../lib/api";
import { LEADS_PAGE_SIZE } from "../lib/leadsQuery";
import { ResearchProgressPanel } from "./ResearchProgressPanel";
import { TriageBadge } from "./TriageBadge";
import { CompanyLogo } from "./CompanyLogo";

const FINISHED_LABELS: Record<string, { text: string; className: string } | undefined> = {
  COMPLETED: { text: "Completed", className: "bg-emerald-50 text-emerald-800" },
  PARTIAL: { text: "Partial", className: "bg-amber-50 text-amber-800" },
};
const PAGE_BUTTON_CLASS =
  "rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:opacity-40";

interface LeadsSectionProps {
  title: string;
  description: string;
  emptyText: string;
  leads: LeadItem[];
  isLoading: boolean;
  error: Error | null;
  page: number;
  onPageChange: (page: number) => void;
  expandedJobId: string | null;
  /** Job whose progress is already open above the sections, so its row must not repeat it. */
  pinnedJobId: string | null;
  onToggle: (jobId: string | null) => void;
  onRemove: (lead: LeadItem) => void;
  headerAction?: React.ReactNode;
}

export const LeadsSection: React.FC<LeadsSectionProps> = ({
  title,
  description,
  emptyText,
  leads,
  isLoading,
  error,
  page,
  onPageChange,
  expandedJobId,
  pinnedJobId,
  onToggle,
  onRemove,
  headerAction,
}) => (
  <section aria-label={title} className="space-y-3">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h2 className="text-base font-semibold text-slate-900">{title}</h2>
        <p className="text-xs text-slate-500">{description}</p>
      </div>
      {headerAction}
    </div>
    <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
      {isLoading ? (
        <div role="status" aria-label={`Loading ${title}`} className="space-y-3 p-5">
          {[0, 1].map((idx) => (
            <div key={idx} className="h-12 animate-pulse rounded-lg bg-slate-100" />
          ))}
        </div>
      ) : error ? (
        <div role="alert" className="p-6 text-sm text-rose-700">Error loading leads: {error.message}</div>
      ) : leads.length === 0 ? (
        <p className="p-6 text-center text-sm text-slate-500">{emptyText}</p>
      ) : (
        <div className="overflow-x-auto">
          <table aria-label={title} className="w-full min-w-[720px] text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-5 py-3">Company</th>
                <th className="px-5 py-3">Country</th>
                <th className="px-5 py-3">Research Status</th>
                <th className="px-5 py-3">Triage</th>
                <th className="px-5 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {leads.map((lead) => {
                const isExpanded = Boolean(lead.latest_job_id && expandedJobId === lead.latest_job_id);
                const label = FINISHED_LABELS[lead.latest_job_status || ""];
                return (
                  <React.Fragment key={lead.id}>
                    <tr className="hover:bg-slate-50">
                      <td className="max-w-xs px-5 py-3">
                        <div className="flex items-center gap-2.5">
                          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-indigo-100 bg-indigo-50 text-indigo-600">
                            <CompanyLogo domain={lead.website} />
                          </div>
                          <div className="min-w-0">
                            <div className="break-words font-medium text-slate-900">{lead.company_name}</div>
                            <div className="break-all text-xs text-slate-500">{lead.website || "Auto-discovery"}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-5 py-3 text-slate-700">{lead.country}</td>
                      <td className="px-5 py-3">
                        <span className={`rounded px-2 py-0.5 text-xs font-medium ${label?.className || "bg-slate-100 text-slate-700"}`}>
                          {label?.text || lead.latest_job_status || lead.status}
                        </span>
                      </td>
                      <td className="px-5 py-3">
                        <TriageBadge tier={lead.triage_tier} action={lead.triage_action} rule={lead.triage_rule} />
                      </td>
                      <td className="px-5 py-3 text-right">
                        <div className="inline-flex items-center justify-end gap-2 whitespace-nowrap">
                          <Link
                            to={`/companies/${lead.company_id}${lead.latest_job_id ? `?job_id=${lead.latest_job_id}` : ""}`}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200/80 bg-indigo-50/40 px-3 py-1.5 text-xs font-medium text-indigo-600 transition-all duration-150 hover:-translate-y-0.5 hover:border-indigo-300 hover:bg-indigo-50 hover:shadow-sm"
                          >
                            <BarChart2 className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Intelligence</span>
                          </Link>
                          {lead.latest_job_id && (
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              onClick={() => onToggle(isExpanded ? null : lead.latest_job_id)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200/80 bg-indigo-50/40 px-3 py-1.5 text-xs font-medium text-indigo-600 transition-all duration-150 hover:-translate-y-0.5 hover:border-indigo-300 hover:bg-indigo-50 hover:shadow-sm"
                            >
                              <SquareActivity className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>Progress</span>
                              {isExpanded ? (
                                <ChevronUp className="h-3 w-3" />
                              ) : (
                                <ChevronDown className="h-3 w-3" />
                              )}
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => onRemove(lead)}
                            aria-label={`Remove ${lead.company_name}`}
                            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-rose-600 transition-all duration-150 hover:-translate-y-0.5 hover:bg-rose-50 hover:text-rose-800"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Remove
                          </button>
                        </div>
                      </td>
                    </tr>
                    {isExpanded && lead.latest_job_id && pinnedJobId !== lead.latest_job_id && (
                      <tr className="bg-slate-50/70">
                        <td colSpan={5} className="px-5 py-4">
                          <ResearchProgressPanel jobId={lead.latest_job_id} />
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>

    {(page > 0 || leads.length === LEADS_PAGE_SIZE) && (
      <div className="flex items-center justify-between text-xs text-slate-600">
        <span>
          {leads.length > 0
            ? `Showing ${page * LEADS_PAGE_SIZE + 1}–${page * LEADS_PAGE_SIZE + leads.length}`
            : "No more leads"}
        </span>
        <div className="flex items-center gap-2">
          <button type="button" disabled={page === 0} onClick={() => onPageChange(page - 1)} className={PAGE_BUTTON_CLASS}>
            Previous
          </button>
          <button
            type="button"
            disabled={leads.length < LEADS_PAGE_SIZE}
            onClick={() => onPageChange(page + 1)}
            className={PAGE_BUTTON_CLASS}
          >
            Next
          </button>
        </div>
      </div>
    )}
  </section>
);
