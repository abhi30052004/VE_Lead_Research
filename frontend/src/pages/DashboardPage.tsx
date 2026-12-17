import React, { useEffect, useId } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  AlertTriangle,
  BarChart2,
  Building2,
  CheckCircle2,
  Clock,
  FlaskConical,
  Globe,
  Layers,
  Loader2,
  Plus,
  RefreshCw,
  SquareActivity,
  Target,
  TrendingUp,
  Users,
  XCircle,
} from "lucide-react";
import { prefetchLeads } from "../lib/leadsQuery";
import { api } from "../lib/api";
import { TriageBadge } from "../components/TriageBadge";
import { CompanyLogo } from "../components/CompanyLogo";
import { CountUp } from "../components/reactbits/CountUp";
import { FadeContent } from "../components/reactbits/FadeContent";
import { SpotlightCard } from "../components/reactbits/SpotlightCard";

const isEvidenceWarning = (message?: string | null) =>
  Boolean(message && /insufficient\s+(company\s+)?evidence/i.test(message));

type KpiTone = "indigo" | "emerald" | "sky" | "amber" | "rose";

const TONE_STYLES: Record<
  KpiTone,
  {
    iconBg: string;
    iconText: string;
    stroke: string;
    fillStart: string;
    accent: string;
  }
> = {
  indigo: {
    iconBg: "bg-indigo-50 text-indigo-600",
    iconText: "text-indigo-600",
    stroke: "#6366f1",
    fillStart: "rgba(99, 102, 241, 0.22)",
    accent: "text-indigo-600",
  },
  emerald: {
    iconBg: "bg-emerald-50 text-emerald-600",
    iconText: "text-emerald-600",
    stroke: "#10b981",
    fillStart: "rgba(16, 185, 129, 0.22)",
    accent: "text-emerald-600",
  },
  sky: {
    iconBg: "bg-sky-50 text-sky-600",
    iconText: "text-sky-600",
    stroke: "#0ea5e9",
    fillStart: "rgba(14, 165, 233, 0.22)",
    accent: "text-sky-600",
  },
  amber: {
    iconBg: "bg-amber-50 text-amber-600",
    iconText: "text-amber-600",
    stroke: "#f59e0b",
    fillStart: "rgba(245, 158, 11, 0.22)",
    accent: "text-amber-600",
  },
  rose: {
    iconBg: "bg-rose-50 text-rose-600",
    iconText: "text-rose-600",
    stroke: "#f43f5e",
    fillStart: "rgba(244, 63, 94, 0.22)",
    accent: "text-rose-600",
  },
};

const statusBadgeStyle = (status: string) => {
  if (status === "COMPLETED") return "border-emerald-200 bg-emerald-50 text-emerald-800";
  if (status === "PARTIAL") return "border-amber-200 bg-amber-50 text-amber-800";
  if (status === "FAILED" || status === "CANCELLED") return "border-rose-200 bg-rose-50 text-rose-700";
  if (status === "RUNNING" || status === "RETRYING") return "border-indigo-200 bg-indigo-50 text-indigo-700";
  return "border-slate-200 bg-slate-100 text-slate-700";
};

const StatusIcon: React.FC<{ status: string }> = ({ status }) => {
  if (status === "COMPLETED") return <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />;
  if (status === "PARTIAL") return <AlertTriangle className="h-3.5 w-3.5 text-amber-600" aria-hidden="true" />;
  if (status === "FAILED" || status === "CANCELLED") return <XCircle className="h-3.5 w-3.5 text-rose-600" aria-hidden="true" />;
  if (status === "RUNNING" || status === "RETRYING") return <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600" aria-hidden="true" />;
  return <Clock className="h-3.5 w-3.5 text-slate-500" aria-hidden="true" />;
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
        <button
          type="button"
          onClick={() => void refetch()}
          disabled={isFetching}
          className="mt-3 block rounded-lg border border-rose-300 px-4 py-2 font-medium"
        >
          {isFetching ? "Retrying…" : "Try again"}
        </button>
      </div>
    );
  }
  if (!data) return null;

  const lowCount = data.triage_distribution.LOW;
  const medCount = data.triage_distribution.MEDIUM;
  const highCount = data.triage_distribution.HIGH;
  const triageTotal = lowCount + medCount + highCount;
  const triageDenominator = triageTotal || 1;

  const queuedCount = data.research_queued ?? 0;
  const activeCount = data.research_actively_running ?? Math.max(0, data.research_running - queuedCount);
  const completedOnly = data.research_completed_only ?? data.research_completed;
  const partialCount = data.research_partial ?? 0;
  const queueDegraded = Boolean(health.data && !health.data.research_ready);

  const avgOpportunity = Math.max(0, Math.min(100, data.opportunity_overview.average_opportunity_score));

  return (
    <div className="min-w-0 space-y-5">
      {/* Hero Banner */}
      <div className="dashboard-hero relative flex flex-wrap items-center justify-between gap-5 overflow-hidden">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -right-16 -top-16 h-56 w-56 rounded-full bg-indigo-100/60 blur-2xl"
        />
        <div className="relative z-10 flex items-center gap-4">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-indigo-100 bg-indigo-50 text-indigo-600 shadow-2xs">
            <Layers className="h-6 w-6" aria-hidden="true" />
          </div>
          <div>
            <p className="mb-1 text-[11px] font-medium uppercase tracking-[0.16em] text-indigo-700">
              Your research workspace
            </p>
            <h1 className="text-2xl font-semibold text-slate-900">Lead Research Dashboard</h1>
            <p className="text-sm text-slate-500">
              Automated company verification, risk triage, and outsourcing potential.
            </p>
          </div>
        </div>

        <div className="relative z-10 flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => {
              void refetch();
              void health.refetch();
            }}
            disabled={isFetching}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh
          </button>
          <Link
            to="/leads"
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            Add / Import Leads
          </Link>
        </div>
      </div>

      {queueDegraded && health.data && (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <div className="space-y-1">
            <div className="font-medium">
              Background queue unavailable — {health.data.outbox.pending + health.data.outbox.failed} pending outbox
              job(s) retained safely
            </div>
            <div>
              Broker: <b>{health.data.broker.detail}</b> · Worker: <b>{health.data.worker.detail}</b> · Waiting jobs:{" "}
              <b>{health.data.outbox.waiting_for_worker ?? queuedCount}</b>. New leads remain safely queued and will
              dispatch automatically once Redis and a Celery worker are online.
            </div>
          </div>
        </div>
      )}

      {/* 5 KPI Cards with Sparklines */}
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-5">
        <KpiCard
          icon={Users}
          label="Total Leads"
          value={data.total_leads}
          tone="indigo"
          sparkPoints="0,24 14,20 26,22 40,12 52,16 68,6 80,10"
        />
        <KpiCard
          icon={CheckCircle2}
          label="Completed Research"
          value={data.research_completed}
          subtitle={partialCount > 0 ? `Complete: ${completedOnly} · Partial: ${partialCount}` : undefined}
          tone="emerald"
          sparkPoints="0,26 16,22 30,14 44,18 58,9 70,12 80,5"
        />
        <KpiCard
          icon={FlaskConical}
          label="Active Research"
          value={activeCount}
          subtitle="Worker processing now"
          tone="sky"
          sparkPoints="0,24 18,22 32,16 46,6 60,18 72,14 80,19"
        />
        <KpiCard
          icon={Clock}
          label="Queued / Waiting"
          value={queuedCount}
          subtitle={queueDegraded ? "Waiting for Redis / worker" : "Awaiting worker pickup"}
          tone="amber"
          sparkPoints="0,22 18,24 34,20 48,18 62,14 72,17 80,16"
        />
        <KpiCard
          icon={AlertCircle}
          label="Research Failures"
          value={data.research_failures}
          tone="rose"
          sparkPoints="0,22 16,18 32,21 48,19 64,15 74,18 80,20"
        />
      </div>

      {/* Distribution Donut & Opportunity Overview */}
      <FadeContent>
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* Triage Risk Distribution */}
          <div className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs">
            <div className="mb-4 flex items-center gap-2">
              <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                <Layers className="h-4 w-4" aria-hidden="true" />
              </div>
              <h2 className="text-base font-medium text-slate-900">Triage Risk Distribution</h2>
            </div>

            <div className="flex flex-col items-center gap-6 sm:flex-row">
              <TriageDonut
                low={lowCount}
                medium={medCount}
                high={highCount}
                totalLeads={data.total_leads}
              />
              <div className="min-w-0 flex-1 w-full space-y-3">
                <DistBar label="Low (Proceed)" count={lowCount} total={triageDenominator} dotColor="bg-emerald-500" barColor="bg-emerald-500" />
                <DistBar label="Medium (Review)" count={medCount} total={triageDenominator} dotColor="bg-amber-500" barColor="bg-amber-500" />
                <DistBar label="High (Escalate)" count={highCount} total={triageDenominator} dotColor="bg-rose-500" barColor="bg-rose-500" />
              </div>
            </div>
          </div>

          {/* Opportunity Overview */}
          <div className="rounded-2xl border border-slate-200/90 bg-white p-5 shadow-xs">
            <div className="mb-4 flex items-center gap-2">
              <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                <Target className="h-4 w-4" aria-hidden="true" />
              </div>
              <h2 className="text-base font-medium text-slate-900">Opportunity Overview</h2>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="rounded-xl border border-slate-200/70 bg-slate-50/80 p-4">
                <div className="text-xs font-medium text-slate-500">Avg Opportunity Score</div>
                <div className="mt-2 flex items-baseline gap-1 text-2xl font-semibold tabular-nums text-slate-900">
                  <CountUp to={data.opportunity_overview.average_opportunity_score} decimals={1} />
                  <span className="text-xs font-normal text-slate-500">/ 100</span>
                </div>
                <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-slate-200/80">
                  <div
                    className="h-full rounded-full bg-indigo-600 transition-all duration-500"
                    style={{ width: `${avgOpportunity}%` }}
                  />
                </div>
              </div>

              <div className="rounded-xl border border-indigo-100 bg-indigo-50/70 p-4">
                <div className="flex items-center gap-1.5 text-xs font-medium text-indigo-700">
                  <TrendingUp className="h-4 w-4 text-indigo-600" aria-hidden="true" />
                  <span>High-Opportunity Leads (60+)</span>
                </div>
                <div className="mt-2 text-2xl font-semibold tabular-nums text-indigo-900">
                  <CountUp to={data.opportunity_overview.high_opportunity_count} />
                </div>
              </div>
            </div>
          </div>
        </div>
      </FadeContent>

      {/* Recent Research Activity */}
      <div className="rounded-2xl border border-slate-200/90 bg-white shadow-xs">
        <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
              <Layers className="h-4 w-4" aria-hidden="true" />
            </div>
            <h2 className="text-base font-medium text-slate-900">Recent Research Activity</h2>
          </div>
          <Link to="/history" className="shrink-0 text-xs font-medium text-indigo-700 hover:underline">
            View history →
          </Link>
        </div>

        {data.recent_research.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No research jobs yet. Add a lead or import a CSV to trigger automatic research.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table aria-label="Recent research activity" className="w-full min-w-[760px] text-left text-sm">
              <thead className="bg-slate-50/80 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-5 py-3 font-medium">Company</th>
                  <th className="px-5 py-3 font-medium">Country</th>
                  <th className="px-5 py-3 font-medium">Job Status</th>
                  <th className="px-5 py-3 font-medium">Triage</th>
                  <th className="px-5 py-3 font-medium">Risk / Opp</th>
                  <th className="px-5 py-3 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.recent_research.map((item) => (
                  <tr key={item.job_id} className="hover:bg-slate-50/70">
                    <td className="max-w-xs px-5 py-3">
                      <div className="flex items-center gap-2.5">
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-indigo-100 bg-indigo-50 text-indigo-600">
                          <CompanyLogo domain={item.domain} />
                        </div>
                        <div className="min-w-0">
                          <div className="break-words font-medium text-slate-900">{item.company_name}</div>
                          <div className="break-all text-xs text-slate-500">
                            {item.domain || "Website pending discovery"}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="px-5 py-3 text-xs text-slate-600">
                      <span className="inline-flex items-center gap-1.5">
                        <Globe className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                        <span>{item.country}</span>
                      </span>
                    </td>
                    <td className="px-5 py-3">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${statusBadgeStyle(
                          item.status
                        )}`}
                      >
                        <StatusIcon status={item.status} />
                        <span>
                          {item.status} ({item.progress_pct}%)
                        </span>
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
                      Risk: <span className="font-medium text-slate-900">{item.risk ?? "-"}</span> · Opp:{" "}
                      <span className="font-medium text-slate-900">{item.opportunity ?? "-"}</span>
                    </td>
                    <td className="px-5 py-3 text-right whitespace-nowrap">
                      <div className="inline-flex items-center justify-end gap-2">
                        <Link
                          to={`/companies/${item.company_id}?job_id=${item.job_id}`}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200/80 bg-indigo-50/40 px-3 py-1.5 text-xs font-medium text-indigo-600 transition hover:border-indigo-300 hover:bg-indigo-50"
                        >
                          <BarChart2 className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Intelligence</span>
                        </Link>
                        <Link
                          to={`/leads?job_id=${item.job_id}`}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200/80 bg-indigo-50/40 px-3 py-1.5 text-xs font-medium text-indigo-600 transition hover:border-indigo-300 hover:bg-indigo-50"
                        >
                          <SquareActivity className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Progress</span>
                        </Link>
                      </div>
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
  tone: KpiTone;
  sparkPoints: string;
}> = ({ icon: Icon, label, value, subtitle, tone, sparkPoints }) => {
  const gradId = useId();
  const s = TONE_STYLES[tone];

  return (
    <SpotlightCard className={`metric-card border border-slate-200/90 bg-white p-4 ${s.accent}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${s.iconBg}`}>
            <Icon className="h-4 w-4" aria-hidden="true" />
          </div>
          <span className="text-xs font-medium text-slate-600">{label}</span>
        </div>
      </div>

      <div className="mt-3 flex items-end justify-between gap-2">
        <div className="min-w-0">
          <div className="text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">
            <CountUp to={value} />
          </div>
          {subtitle && <div className="mt-1 truncate text-[11px] text-slate-500">{subtitle}</div>}
        </div>

        <svg viewBox="0 0 80 28" className="h-7 w-20 shrink-0" aria-hidden="true">
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={s.fillStart} />
              <stop offset="100%" stopColor="rgba(255,255,255,0)" />
            </linearGradient>
          </defs>
          <polygon points={`0,28 ${sparkPoints} 80,28`} fill={`url(#${gradId})`} />
          <polyline
            fill="none"
            stroke={s.stroke}
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            points={sparkPoints}
          />
        </svg>
      </div>
    </SpotlightCard>
  );
};

const TriageDonut: React.FC<{
  low: number;
  medium: number;
  high: number;
  totalLeads: number;
}> = ({ low, medium, high, totalLeads }) => {
  const total = low + medium + high;
  const r = 36;
  const c = 2 * Math.PI * r;
  const segments =
    total > 0
      ? [
          { value: low, color: "#10b981" },
          { value: medium, color: "#f59e0b" },
          { value: high, color: "#f43f5e" },
        ]
      : [];

  let offsetAcc = 0;

  return (
    <div className="relative flex h-28 w-28 shrink-0 items-center justify-center">
      <svg viewBox="0 0 92 92" className="h-28 w-28 -rotate-90" aria-hidden="true">
        <circle cx="46" cy="46" r={r} fill="none" stroke="#e2e8f0" strokeWidth="10" />
        {segments.map((seg, idx) => {
          if (seg.value <= 0) return null;
          const dash = (seg.value / total) * c;
          const dashOffset = -offsetAcc;
          offsetAcc += dash;
          return (
            <circle
              key={idx}
              cx="46"
              cy="46"
              r={r}
              fill="none"
              stroke={seg.color}
              strokeWidth="10"
              strokeDasharray={`${dash} ${c - dash}`}
              strokeDashoffset={dashOffset}
            />
          );
        })}
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="text-xl font-semibold tabular-nums leading-none text-slate-900">{totalLeads}</span>
        <span className="mt-0.5 text-[11px] text-slate-500">Leads</span>
      </div>
    </div>
  );
};

const DistBar: React.FC<{
  label: string;
  count: number;
  total: number;
  dotColor: string;
  barColor: string;
}> = ({ label, count, total, dotColor, barColor }) => {
  const pct = Math.round((count / total) * 100);
  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-xs text-slate-700">
        <span className="inline-flex items-center gap-2 font-medium">
          <span className={`h-2 w-2 rounded-full ${dotColor}`} aria-hidden="true" />
          <span>{label}</span>
        </span>
        <span className="tabular-nums text-slate-600">
          {count} ({pct}%)
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
        <div className={`h-full rounded-full transition-all duration-500 ${barColor}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
};
