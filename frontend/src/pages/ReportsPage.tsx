import React, { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { api } from "../lib/api";
import { CompanyReport } from "../components/CompanyReport";

export const ReportsPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [downloadError, setDownloadError] = useState("");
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

  async function download(format: "json" | "markdown" | "pdf") {
    if (!preview.data) return;
    setDownloadError("");
    try {
      const blob = format === "json"
        ? new Blob([JSON.stringify(preview.data, null, 2)], { type: "application/json" })
        : await api.downloadReportBlob(jobId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `ve_report_${jobId}.${format === "markdown" ? "md" : format}`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setDownloadError((error as Error).message);
    }
  }

  return (
    <div className="min-w-0 space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h1 className="text-xl font-semibold text-slate-900">Reports and exports</h1>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <select aria-label="Report" value={jobId} disabled={!jobId}
            onChange={(event) => { setSearchParams({ job_id: event.target.value }); setDownloadError(""); }}
            className="max-w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm">
            {!jobId && <option value="">No finalized reports</option>}
            {jobId && !reportJobs.some((job) => job.job_id === jobId) && (
              <option value={jobId}>{preview.data?.company.name || "Selected report"}</option>
            )}
            {reportJobs.map((job) => <option key={job.job_id} value={job.job_id}>{job.company_name} ({job.status})</option>)}
          </select>
          {(["pdf", "markdown", "json"] as const).map((format) => (
            <button key={format} type="button" disabled={!preview.data} onClick={() => void download(format)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 disabled:opacity-50">
              <Download className="h-3.5 w-3.5" /> {format === "markdown" ? "Markdown" : format.toUpperCase()}
            </button>
          ))}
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
