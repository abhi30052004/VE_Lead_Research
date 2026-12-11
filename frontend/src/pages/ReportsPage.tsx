import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { api } from "../lib/api";
import { TriageBadge } from "../components/TriageBadge";

export const ReportsPage: React.FC = () => {
  const [selectedJobId, setSelectedJobId] = useState("");
  const { data: stats } = useQuery({ queryKey: ["dashboard-stats"], queryFn: api.getDashboardStats });
  const jobId = selectedJobId || stats?.recent_research?.[0]?.job_id || "";

  const { data: report, isLoading, isError, error } = useQuery({
    queryKey: ["json-report", jobId],
    queryFn: () => api.getJsonReport(jobId),
    enabled: Boolean(jobId),
  });

  const handleDownload = async (fmt: "markdown" | "pdf") => {
    if (!jobId) return;
    const blob = await api.downloadReportBlob(jobId, fmt);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `ve_report_${jobId}.${fmt === "markdown" ? "md" : "pdf"}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDownloadJson = () => {
    if (!report) return;
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `ve_report_${jobId}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Research Reports & Exports</h1>
          <p className="text-sm text-slate-500">Web view and PDF, Markdown, and JSON exports with evidence citations.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={jobId}
            onChange={(e) => setSelectedJobId(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            {(stats?.recent_research || []).map((r) => (
              <option key={r.job_id} value={r.job_id}>
                {r.company_name} ({r.status})
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => handleDownload("pdf")}
            disabled={!jobId}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
          >
            <Download className="h-3.5 w-3.5" /> PDF
          </button>
          <button
            type="button"
            onClick={() => handleDownload("markdown")}
            disabled={!jobId}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <Download className="h-3.5 w-3.5" /> Markdown
          </button>
          <button
            type="button"
            onClick={handleDownloadJson}
            disabled={!report}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <Download className="h-3.5 w-3.5" /> JSON
          </button>
        </div>
      </div>

      {!jobId ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          No reports available yet.
        </div>
      ) : isLoading ? (
        <div className="p-6 text-sm text-slate-500">Generating report preview...</div>
      ) : isError ? (
        <div className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{(error as Error).message}</div>
      ) : report ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs space-y-5">
          <div className="rounded-lg bg-slate-50 p-3 text-xs italic text-slate-600">{report.disclaimer}</div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-xl font-bold text-slate-900">{report.company.name}</h2>
              <p className="text-xs text-slate-500">
                {report.company.domain || "No domain"} · {report.company.country}
              </p>
            </div>
            <TriageBadge
              tier={report.triage.tier}
              action={report.triage.action}
              insufficientData={report.triage.insufficient_data}
              rule={report.triage.rule_fired}
            />
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            {Object.entries(report.scores || {})
              .filter(([k]) => !["rationale", "missing_information"].includes(k))
              .map(([k, v]) => (
                <div key={k} className="rounded-lg border border-slate-200 p-3">
                  <div className="text-[11px] uppercase text-slate-500">{k.replace("_", " ")}</div>
                  <div className="mt-1 text-lg font-bold">{String(v)}</div>
                </div>
              ))}
          </div>
          <p className="text-xs text-slate-600">{report.scores?.rationale}</p>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Evidence Citations ({(report.evidence || []).length})</h3>
            <ul className="space-y-1 text-xs text-slate-600">
              {(report.evidence || []).slice(0, 15).map((ev: any) => (
                <li key={ev.id}>
                  <code>{ev.id.slice(0, 8)}</code> [{ev.agent}] <b>{ev.title}</b> — {ev.url}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}
    </div>
  );
};
