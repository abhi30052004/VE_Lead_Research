import React, { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { CompanyReport } from "../components/CompanyReport";
import { ExportReportMenu } from "../components/ExportReportMenu";
import { MaterialSelect } from "../components/MaterialSelect";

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
          {preview.data && jobId && (
            <ExportReportMenu
              jobId={jobId}
              companyName={preview.data.company.name}
              researchDate={preview.data.research_metadata?.research_date || preview.data.job.completed_at || preview.data.generated_at}
              isPartial={preview.data.job.status === "PARTIAL" || preview.data.research_metadata?.completion_status === "PARTIAL"}
              variant="secondary"
              onError={setDownloadError}
            />
          )}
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
