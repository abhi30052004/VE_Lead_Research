import React, { useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Briefcase } from "lucide-react";
import { api } from "../lib/api";
import { PageLoader } from "../components/PageLoader";

export const SalesOpportunitiesPage: React.FC = () => {
  const { companyId: routeCompanyId } = useParams();
  const [selectedJobId, setSelectedJobId] = useState("");

  const stats = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: api.getDashboardStats,
    retry: false,
  });

  const recentJobs = stats.data?.recent_research || [];
  const matchedByCompany = routeCompanyId
    ? recentJobs.find((j) => j.company_id === routeCompanyId)?.job_id
    : undefined;
  const activeJobId = selectedJobId || matchedByCompany || recentJobs[0]?.job_id || "";

  const jobQuery = useQuery({
    queryKey: ["research-job-opp", activeJobId],
    queryFn: () => api.getResearchJob(activeJobId),
    enabled: Boolean(activeJobId),
  });

  if (stats.isLoading) return <PageLoader label="Loading VE sales opportunities..." />;

  const a6 = (jobQuery.data?.partial_results?.a6_opportunity || {}) as {
    outsourcing_suitability?: string;
    company_size_band?: string;
    business_maturity?: string;
    hiring_potential?: string;
    assumptions_and_limitations?: string[];
    recommendations?: {
      service_area: string;
      suitability: string;
      observed_signal?: string;
      potential_requirement?: string;
      suggested_sales_approach?: string;
      reasoning?: string;
      confidence: number;
      confidence_level?: string;
      evidence_ids?: string[];
      assumptions_and_limitations?: string[];
    }[];
  };
  const recs = a6.recommendations || [];

  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">VE Sales Opportunities</h1>
          <p className="text-sm text-slate-500">
            Inferred Virtual Employee service-catalog fit grounded in observed business signals (independent of company risk).
          </p>
        </div>
        {recentJobs.length > 0 && (
          <select
            aria-label="Select researched company"
            value={activeJobId}
            onChange={(e) => setSelectedJobId(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800"
          >
            {recentJobs.map((j) => (
              <option key={j.job_id} value={j.job_id}>
                {j.company_name} (Opp: {j.opportunity ?? "-"})
              </option>
            ))}
          </select>
        )}
      </div>

      {!activeJobId ? (
        <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
          No completed research jobs available yet.
        </div>
      ) : jobQuery.isLoading ? (
        <PageLoader label="Loading opportunity analysis..." />
      ) : jobQuery.isError ? (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
          Failed to load opportunities: {(jobQuery.error as Error).message}
        </div>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-xs text-slate-500">Outsourcing Suitability (Inferred)</div>
              <div className="mt-1 text-lg font-bold text-indigo-700">{a6.outsourcing_suitability || "UNKNOWN"}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-xs text-slate-500">Estimated Size Band</div>
              <div className="mt-1 text-sm font-semibold text-slate-900">{a6.company_size_band || "Unknown"}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-xs text-slate-500">Hiring Potential</div>
              <div className="mt-1 text-sm font-semibold text-slate-900">{a6.hiring_potential || "Unknown"}</div>
            </div>
          </div>

          {recs.length === 0 ? (
            <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-500">
              Available public evidence did not support specific Virtual Employee service recommendations.
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              {recs.map((rec, idx) => (
                <article key={idx} className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Briefcase className="h-4 w-4 text-indigo-600" />
                      <h2 className="text-base font-semibold text-slate-900">{rec.service_area}</h2>
                    </div>
                    <span className="rounded bg-indigo-50 px-2 py-0.5 text-xs font-semibold text-indigo-700">
                      {rec.suitability} · {rec.confidence_level || `${Math.round(rec.confidence * 100)}%`} (Inferred)
                    </span>
                  </div>
                  <dl className="mt-3 space-y-2 text-xs">
                    <div>
                      <dt className="font-semibold text-slate-700">Observed Business Signal</dt>
                      <dd className="text-slate-600">{rec.observed_signal || rec.reasoning}</dd>
                    </div>
                    {rec.potential_requirement && (
                      <div>
                        <dt className="font-semibold text-slate-700">Potential Requirement (Unconfirmed)</dt>
                        <dd className="text-slate-600">{rec.potential_requirement}</dd>
                      </div>
                    )}
                    {rec.suggested_sales_approach && (
                      <div>
                        <dt className="font-semibold text-slate-700">Suggested Sales Approach</dt>
                        <dd className="text-slate-600">{rec.suggested_sales_approach}</dd>
                      </div>
                    )}
                    {(rec.assumptions_and_limitations?.length || 0) > 0 && (
                      <div>
                        <dt className="font-semibold text-slate-700">Assumptions &amp; Limitations</dt>
                        <dd className="text-slate-500">{rec.assumptions_and_limitations?.join(" ")}</dd>
                      </div>
                    )}
                  </dl>
                </article>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
};
