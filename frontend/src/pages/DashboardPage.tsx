import React, { useEffect } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, AlertTriangle, CheckCircle2, Clock, RefreshCw, Sparkles, TrendingUp, Users } from "lucide-react";
import { prefetchLeads } from "../lib/leadsQuery";
import { api } from "../lib/api";
import { TriageBadge } from "../components/TriageBadge";
import { CountUp } from "../components/reactbits/CountUp";
import { FadeContent } from "../components/reactbits/FadeContent";
import { SpotlightCard } from "../components/reactbits/SpotlightCard";

const isEvidenceWarning = (message?: string | null) =>
  Boolean(message && /insufficient\s+(company\s+)?evidence/i.test(message));

const toneClasses: Record<"indigo" | "emerald" | "amber" | "rose", string> = {
  indigo: "text-indigo-600",
  emerald: "text-emerald-600",
  amber: "text-amber-600",
  rose: "text-rose-600",
};

const statusBadgeStyle = (status: string) => {
  if (status === "COMPLETED") return "bg-emerald-50 text-emerald-700";
  if (status === "PARTIAL") return "bg-amber-50 text-amber-800";
  if (status === "FAILED" || status === "CANCELLED") return "bg-rose-50 text-rose-700";
  if (status === "RUNNING" || status === "RETRYING") return "bg-indigo-50 text-indigo-700";
  return "bg-slate-100 text-slate-700";
};

export const DashboardPage: React.FC = () => {
  const qc = useQueryClient();
  const { data, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ["dashboard-stats"],
    queryFn: ({ signal }) => api.getDashboardStats({ signal }),
    refetchInterval: (query) => (query.state.data?.research_running ? 4000 : false),
  });

  const health = useQuery({
    queryKey: ["health-ready"],
    queryFn: ({ signal }) => api.getHealthReady({ signal }),
    retry: false,
    staleTime: 30_000,
    refetchInterval: (query) => (query.state.data && !query.state.data.research_ready ? 15_000 : 60_000),
  });

  // Preload the primary Leads workspace once the dashboard is ready.
  const loaded = Boolean(data);
  useEffect(() => {
    if (!loaded) return;
    void import("./LeadsPage");
    prefetchLeads(qc);
  }, [loaded, qc]);

  useEffect(() => {
    for (const item of data?.recent_research || []) {
      if (isEvidenceWarning(item.error_message)) {
        console.warn(`[Dashboard] ${item.company_name}: ${item.error_message}`);
      }
    }
  }, [data?.recent_research]);

  if (isLoading) return null;
  if (isError) {
    return (
      <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
        Failed to load dashboard: {(error as Error).message}
        <button type="button" onClick={() => void refetch()} disabled={isFetching} className="mt-3 block rounded-lg border border-rose-300 px-4 py-2 font-semibold">{isFetching ? "Retrying…" : "Try again"}</button>
      </div>
    );
  }
  if (!data) return null;

  const totalTriage =
    data.triage_distribution.LOW + data.triage_distribution.MEDIUM + data.triage_distribution.HIGH || 1;
  const queuedCount = data.research_queued ?? 0;
  const activeCount = data.research_actively_running ?? Math.max(0, data.research_running - queuedCount);
  const completedOnly = data.research_completed_only ?? data.research_completed;
  const partialCount = data.research_partial ?? 0;
  const queueDegraded = Boolean(health.data && !health.data.research_ready);

  return (
    <div className="min-w-0 space-y-6">
      <div className="dashboard-hero flex flex-wrap items-center justify-between gap-5">
        <div>
          <p className="mb-3 text-[11px] font-bold uppercase tracking-[0.16em] text-indigo-700">Your research workspace</p>
          <h1 className="text-2xl font-bold text-slate-900">Lead Research Dashboard</h1>
          <p className="text-sm text-slate-500">Automated company verification, risk triage, and outsourcing potential.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => {
              void refetch();
              void health.refetch();
            }}
            disabled={isFetching}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh
          </button>
          <Link
            to="/leads"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            + Add / Import Leads
          </Link>
        </div>
      </div>

      {queueDegraded && health.data && (
        <div role="alert" className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div className="space-y-1">
            <div className="font-semibold">
              Background queue unavailable — {health.data.outbox.pending + health.data.outbox.failed} pending outbox job(s) retained safely
            </div>
            <div>
              Broker: <b>{health.data.broker.detail}</b> · Worker: <b>{health.data.worker.detail}</b> · Waiting jobs: <b>{health.data.outbox.waiting_for_worker ?? queuedCount}</b>. New leads remain safely queued and will dispatch automatically once Redis and a Celery worker are online.
            </div>
          </div>
        </div>
      )}

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5">
        <KpiCard icon={Users} label="Total Leads" value={data.total_leads} tone="indigo" />
        <KpiCard
          icon={CheckCircle2}
          label="Completed Research"
          value={data.research_completed}
          subtitle={partialCount > 0 ? `Complete: ${completedOnly} · Partial: ${partialCount}` : undefined}
          tone="emerald"
        />
        <KpiCard
          icon={Clock}
          label="Active Research"
          value={activeCount}
          subtitle="Worker processing now"
          tone="indigo"
        />
        <KpiCard
          icon={Clock}
          label="Queued / Waiting"
          value={queuedCount}
          subtitle={queueDegraded ? "Waiting for Redis / worker" : "Awaiting worker pickup"}
          tone="amber"
        />
        <KpiCard icon={AlertCircle} label="Research Failures" value={data.research_failures} tone="rose" />
      </div>

      <FadeContent>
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
          <div className="grid grid-cols-1 gap-4 pt-2 sm:grid-cols-2">
            <div className="rounded-lg bg-slate-50 p-4">
              <div className="text-xs font-medium text-slate-500">Avg Opportunity Score</div>
              <div className="mt-1 flex items-baseline gap-1 text-2xl font-bold text-slate-900">
                <CountUp to={data.opportunity_overview.average_opportunity_score} decimals={1} />
                <span className="text-xs font-normal text-slate-500">/ 100</span>
              </div>
            </div>
            <div className="rounded-lg bg-indigo-50 p-4">
              <div className="text-xs font-medium text-indigo-700">High-Opportunity Leads (60+)</div>
              <div className="mt-1 flex items-center gap-1.5 text-2xl font-bold text-indigo-900">
                <TrendingUp className="h-5 w-5 text-indigo-600" />
                <CountUp to={data.opportunity_overview.high_opportunity_count} />
              </div>
            </div>
          </div>
        </div>
      </div>
      </FadeContent>

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
          <h2 className="text-base font-semibold text-slate-900">Recent Research Activity</h2>
          <Link to="/history" className="shrink-0 text-xs font-semibold text-indigo-700 hover:underline">View history →</Link>
        </div>
        {data.recent_research.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No research jobs yet. Add a lead or import a CSV to trigger automatic research.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table aria-label="Recent research activity" className="w-full min-w-[720px] text-left text-sm">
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
                    <td className="max-w-xs px-5 py-3">
                      <div className="break-words font-medium text-slate-900">{item.company_name}</div>
                      <div className="break-all text-xs text-slate-500">{item.domain || "Website pending discovery"}</div>
                    </td>
                    <td className="px-5 py-3 text-slate-600">{item.country}</td>
                    <td className="px-5 py-3">
                      <span className={`rounded px-2 py-0.5 text-xs font-medium ${statusBadgeStyle(item.status)}`}>
                        {item.status} ({item.progress_pct}%)
                      </span>
                      {item.error_message && !isEvidenceWarning(item.error_message) && (
                        <div className="mt-1 max-w-xs truncate text-[11px] text-slate-500" title={item.error_message}>
                          {item.error_message}
                        </div>
                      )}
                    </td>
                    <td className="px-5 py-3">
                      <TriageBadge tier={item.triage_tier} action={item.triage_action} />
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-600">
                      Risk: <b>{item.risk ?? "-"}</b> · Opp: <b>{item.opportunity ?? "-"}</b>
                    </td>
                    <td className="px-5 py-3 text-right whitespace-nowrap space-x-3">
                      <Link to={`/companies/${item.company_id}?job_id=${item.job_id}`} className="text-xs font-semibold text-indigo-600 hover:underline">
                        Intelligence
                      </Link>
                      <Link to={`/leads?job_id=${item.job_id}`} className="text-xs font-medium text-slate-600 hover:underline">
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

const KpiCard: React.FC<{
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: number;
  subtitle?: string;
  tone: "indigo" | "emerald" | "amber" | "rose";
}> = ({ icon: Icon, label, value, subtitle, tone }) => (
  <SpotlightCard className={`metric-card border border-slate-200 bg-white p-5 ${toneClasses[tone]}`}>
    <div className="flex items-center justify-between">
      <span className="text-xs font-medium text-slate-500">{label}</span>
      <Icon className={`h-4 w-4 ${toneClasses[tone]}`} />
    </div>
    <div className="mt-4 text-3xl font-semibold tracking-tight text-slate-900 tabular-nums">
      <CountUp to={value} />
    </div>
    {subtitle && <div className="mt-1 text-[11px] text-slate-500">{subtitle}</div>}
  </SpotlightCard>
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
