import React from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Clock, Sparkles, TrendingUp, Users } from "lucide-react";
import { api } from "../lib/api";
import { PageLoader } from "../components/PageLoader";
import { TriageBadge } from "../components/TriageBadge";

export const DashboardPage: React.FC = () => {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: api.getDashboardStats,
  });

  if (isLoading) return <PageLoader label="Loading dashboard metrics..." />;
  if (isError) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
        Failed to load dashboard: {(error as Error).message}
      </div>
    );
  }
  if (!data) return null;

  const totalTriage =
    data.triage_distribution.LOW + data.triage_distribution.MEDIUM + data.triage_distribution.HIGH || 1;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Lead Research Dashboard</h1>
          <p className="text-sm text-slate-500">Automated company verification, risk triage, and outsourcing potential.</p>
        </div>
        <Link
          to="/leads"
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
        >
          + Add / Import Leads
        </Link>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard icon={Users} label="Total Leads" value={data.total_leads} tone="indigo" />
        <KpiCard icon={CheckCircle2} label="Research Completed" value={data.research_completed} tone="emerald" />
        <KpiCard icon={Clock} label="Research Running" value={data.research_running} tone="amber" />
        <KpiCard icon={AlertCircle} label="Research Failures" value={data.research_failures} tone="rose" />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="mb-4 text-base font-semibold text-slate-900">Triage Risk Distribution</h2>
          <div className="space-y-3">
            <DistBar label="Low (Proceed)" count={data.triage_distribution.LOW} total={totalTriage} color="bg-emerald-500" />
            <DistBar label="Medium (Review)" count={data.triage_distribution.MEDIUM} total={totalTriage} color="bg-amber-500" />
            <DistBar label="High (Escalate)" count={data.triage_distribution.HIGH} total={totalTriage} color="bg-rose-500" />
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="mb-3 flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-indigo-600" />
            <h2 className="text-base font-semibold text-slate-900">Opportunity Overview</h2>
          </div>
          <div className="grid grid-cols-2 gap-4 pt-2">
            <div className="rounded-lg bg-slate-50 p-4">
              <div className="text-xs font-medium text-slate-500">Avg Opportunity Score</div>
              <div className="mt-1 flex items-baseline gap-1 text-2xl font-bold text-slate-900">
                {data.opportunity_overview.average_opportunity_score}
                <span className="text-xs font-normal text-slate-500">/ 100</span>
              </div>
            </div>
            <div className="rounded-lg bg-indigo-50 p-4">
              <div className="text-xs font-medium text-indigo-700">High-Opportunity Leads (60+)</div>
              <div className="mt-1 flex items-center gap-1.5 text-2xl font-bold text-indigo-900">
                <TrendingUp className="h-5 w-5 text-indigo-600" />
                {data.opportunity_overview.high_opportunity_count}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-200 px-5 py-4">
          <h2 className="text-base font-semibold text-slate-900">Recent Research Activity</h2>
        </div>
        {data.recent_research.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No research jobs yet. Add a lead or import a CSV to trigger automatic research.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-5 py-3">Company</th>
                  <th className="px-5 py-3">Country</th>
                  <th className="px-5 py-3">Job Status</th>
                  <th className="px-5 py-3">Triage</th>
                  <th className="px-5 py-3">Risk / Opp</th>
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.recent_research.map((item) => (
                  <tr key={item.job_id} className="hover:bg-slate-50">
                    <td className="px-5 py-3">
                      <div className="font-medium text-slate-900">{item.company_name}</div>
                      <div className="text-xs text-slate-500">{item.domain || "Website pending discovery"}</div>
                    </td>
                    <td className="px-5 py-3 text-slate-600">{item.country}</td>
                    <td className="px-5 py-3">
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                        {item.status} ({item.progress_pct}%)
                      </span>
                    </td>
                    <td className="px-5 py-3">
                      <TriageBadge tier={item.triage_tier} action={item.triage_action} />
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-600">
                      Risk: <b>{item.risk ?? "-"}</b> · Opp: <b>{item.opportunity ?? "-"}</b>
                    </td>
                    <td className="px-5 py-3 text-right space-x-3">
                      <Link to={`/companies/${item.company_id}`} className="text-xs font-semibold text-indigo-600 hover:underline">
                        Intelligence
                      </Link>
                      <Link to={`/progress/${item.job_id}`} className="text-xs font-medium text-slate-600 hover:underline">
                        Progress
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};

const KpiCard: React.FC<{ icon: React.ComponentType<{ className?: string }>; label: string; value: number; tone: string }> = ({
  icon: Icon,
  label,
  value,
  tone,
}) => (
  <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
    <div className="flex items-center justify-between">
      <span className="text-xs font-medium text-slate-500">{label}</span>
      <Icon className={`h-4 w-4 text-${tone}-600`} />
    </div>
    <div className="mt-2 text-2xl font-bold text-slate-900">{value}</div>
  </div>
);

const DistBar: React.FC<{ label: string; count: number; total: number; color: string }> = ({
  label,
  count,
  total,
  color,
}) => {
  const pct = Math.round((count / total) * 100);
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs font-medium text-slate-700">
        <span>{label}</span>
        <span>
          {count} ({pct}%)
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
        <div className={`h-full rounded-full ${color}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
};
