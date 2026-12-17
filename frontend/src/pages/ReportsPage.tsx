import React, { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronDown, Download } from "lucide-react";
import { api, type CompanyReportData } from "../lib/api";
import { saveFile } from "../lib/saveFile";
import { CompanyReport } from "../components/CompanyReport";
import { MaterialSelect } from "../components/MaterialSelect";

const escapeHtml = (value: string) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");

function buildDocBlob(report: CompanyReportData): Blob {
  const sectionHtml = report.sections
    .map(
      (sec) =>
        `<h2>${escapeHtml(sec.title)}</h2>` +
        (sec.findings.length
          ? `<ul>${sec.findings
              .map((f) => `<li><strong>${escapeHtml(f.label)}</strong> (${escapeHtml(f.status)}): ${escapeHtml(f.detail)}</li>`)
              .join("")}</ul>`
          : "<p>No findings recorded.</p>"),
    )
    .join("");
  const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${escapeHtml(report.company.name)} Report</title></head><body><h1>${escapeHtml(report.company.name)} — Lead Research Report</h1><p>Country: ${escapeHtml(report.company.country || "N/A")} | Domain: ${escapeHtml(report.company.domain || "N/A")}</p>${sectionHtml}</body></html>`;
  return new Blob([html], { type: "application/msword;charset=utf-8" });
}

export const ReportsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [downloadError, setDownloadError] = useState("");
  const [downloadOpen, setDownloadOpen] = useState(false);
  const downloadMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!downloadOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (downloadMenuRef.current && !downloadMenuRef.current.contains(event.target as Node)) {
        setDownloadOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [downloadOpen]);
  const stats = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: ({ signal }) => api.getDashboardStats({ signal }),
  });
  const companies = useQuery({
    queryKey: ["companies"],
    queryFn: ({ signal }) => api.listCompanies({ signal }),
    retry: false,
  });
  const mergedJobsMap = new Map<string, { job_id: string; company_name: string; status: string }>();
  for (const job of stats.data?.recent_research || []) {
    if (job.status === "COMPLETED" || job.status === "PARTIAL") {
      mergedJobsMap.set(job.job_id, { job_id: job.job_id, company_name: job.company_name, status: job.status });
    }
  }
  for (const comp of companies.data || []) {
    if (comp.latest_job_id && (comp.latest_job_status === "COMPLETED" || comp.latest_job_status === "PARTIAL") && !mergedJobsMap.has(comp.latest_job_id)) {
      mergedJobsMap.set(comp.latest_job_id, { job_id: comp.latest_job_id, company_name: comp.name, status: comp.latest_job_status });
    }
  }
  const reportJobs = Array.from(mergedJobsMap.values());
  const jobId = searchParams.get("job_id") || reportJobs[0]?.job_id || "";
  const preview = useQuery({
    queryKey: ["json-report", jobId],
    queryFn: ({ signal }) => api.getJsonReport(jobId, { signal }),
    enabled: Boolean(jobId),
    placeholderData: keepPreviousData,
  });

  async function download(format: "pdf" | "doc" | "markdown") {
    if (!preview.data) return;
    setDownloadError("");
    setDownloadOpen(false);
    try {
      const blob = format === "doc"
        ? buildDocBlob(preview.data)
        : await api.downloadReportBlob(jobId, format);
      const ext = format === "markdown" ? "md" : format;
      saveFile(blob, `ve_report_${jobId}.${ext}`);
    } catch (error) {
      setDownloadError((error as Error).message);
    }
  }

  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h1 className="text-xl font-semibold text-slate-900">Reports and exports</h1>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <MaterialSelect
            aria-label="Report"
            value={jobId}
            disabled={!jobId}
            onChange={(val) => { setSearchParams({ job_id: val }); setDownloadError(""); }}
            options={
              !jobId
                ? [{ value: "", label: "No finalized reports" }]
                : [
                    ...(!reportJobs.some((job) => job.job_id === jobId)
                      ? [{ value: jobId, label: preview.data?.company.name || "Selected report" }]
                      : []),
                    ...reportJobs.map((job) => ({ value: job.job_id, label: `${job.company_name} (${job.status})` })),
                  ]
            }
            className="min-w-[14rem] max-w-full"
          />
          <div ref={downloadMenuRef} className="relative inline-block">
            <button
              type="button"
              disabled={!preview.data}
              aria-haspopup="menu"
              aria-expanded={downloadOpen}
              onClick={() => setDownloadOpen((prev) => !prev)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:border-slate-400 hover:bg-slate-50 disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              <span>Download</span>
              <ChevronDown className={`h-3.5 w-3.5 transition-transform duration-150 ${downloadOpen ? "rotate-180" : ""}`} />
            </button>
            {downloadOpen && (
              <div
                role="menu"
                aria-label="Download format"
                className="absolute right-0 z-50 mt-1.5 w-32 rounded-xl border border-slate-200 bg-white py-1 shadow-lg ring-1 ring-slate-950/5"
              >
                {([
                  ["pdf", "PDF"],
                  ["doc", "DOC"],
                  ["markdown", "MD"],
                ] as const).map(([format, label]) => (
                  <button
                    key={format}
                    type="button"
                    role="menuitem"
                    onClick={() => void download(format)}
                    className="flex w-full items-center gap-2 px-3.5 py-2 text-left text-xs font-semibold text-slate-700 transition-colors hover:bg-indigo-50 hover:text-indigo-700"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>{label}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
      {downloadError && <p role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{downloadError}</p>}
      {(preview.isLoading || (!jobId && stats.isLoading)) && (
        <div role="status" aria-label="Loading report" className="space-y-4 rounded-xl border border-slate-200 bg-white p-6">
          <div className="h-7 w-56 animate-pulse rounded bg-slate-200" />
          <div className="h-40 animate-pulse rounded-lg bg-slate-100" />
        </div>
      )}
      {(preview.error || (!jobId && stats.error)) && (
        <p role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{(preview.error || stats.error)?.message}</p>
      )}
      {!jobId && stats.isSuccess && <p className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">No finalized reports are available.</p>}
      {preview.data && <CompanyReport report={preview.data} />}
    </div>
  );
};
