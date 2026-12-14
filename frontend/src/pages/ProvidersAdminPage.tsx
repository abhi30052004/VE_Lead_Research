import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity } from "lucide-react";
import { api } from "../lib/api";
import { PageLoader } from "../components/PageLoader";

export const ProvidersAdminPage: React.FC = () => {
  const qc = useQueryClient();

  const { data: provData, isLoading, isError: provIsError, error: provError } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: usageData } = useQuery({
    queryKey: ["providers-usage"],
    queryFn: api.getProvidersUsage,
  });

  const health = useQuery({
    queryKey: ["health-ready"],
    queryFn: api.getHealthReady,
    retry: false,
  });

  const probeMutation = useMutation({
    mutationFn: api.probeProvidersHealth,
    onSuccess: (res) => {
      qc.setQueryData(["providers"], res);
      qc.invalidateQueries({ queryKey: ["providers-usage"] });
    },
  });

  const recoverMutation = useMutation({
    mutationFn: api.triggerOutboxRecover,
    onSuccess: () => {
      void health.refetch();
      void qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
      void qc.invalidateQueries({ queryKey: ["leads"] });
    },
  });

  if (isLoading) return <PageLoader label="Loading provider status..." />;
  if (provIsError) {
    return (
      <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
        Failed to load providers: {(provError as Error)?.message || "Unknown error"}
      </div>
    );
  }

  const llm = provData?.llm || {};
  const policy = provData?.policy || usageData?.policy;
  const usageRows = usageData?.usage || [];
  const totalLiveCalls = usageRows.reduce((sum, r) => sum + Number(r.live_calls ?? r.total_calls ?? 0), 0);
  const totalCacheHits = usageData?.cache?.total_hits_month ?? usageRows.reduce((sum, r) => sum + Number(r.cache_hits ?? 0), 0);
  const disabledProviders = (provData?.providers || []).filter((p) => p.status === "DISABLED");

  const statusBadgeClass = (status: string) => {
    if (status === "ENABLED" || status === "HEALTHY" || status === "READY") {
      return "bg-emerald-50 text-emerald-700";
    }
    if (status === "DISABLED") {
      return "bg-slate-100 text-slate-600";
    }
    if (status === "QUOTA_EXCEEDED") {
      return "bg-amber-50 text-amber-800";
    }
    if (status === "UNVERIFIED") {
      return "bg-sky-50 text-sky-700";
    }
    return "bg-rose-50 text-rose-700";
  };

  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Providers, Quotas &amp; LLM Administration</h1>
          <p className="text-sm text-slate-500">
            Strict free-only provider gateway. Monthly limit of <code>0</code> or unverified cost means explicitly disabled.
          </p>
        </div>
        <button
          type="button"
          onClick={() => probeMutation.mutate()}
          disabled={probeMutation.isPending}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
        >
          <Activity className="h-4 w-4" />
          {probeMutation.isPending ? "Probing..." : "Run Live Health Probe"}
        </button>
      </div>

      {probeMutation.isError && (
        <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}

      {policy && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-2.5 text-xs text-emerald-900">
          <div>
            <b>Policy:</b>{" "}
            {policy.free_only_mode ? "FREE_ONLY_MODE=true" : "Custom"} ·{" "}
            <code>ALLOW_PAID_PROVIDERS={String(policy.allow_paid_providers)}</code> ·{" "}
            <code>MAX_PAID_API_COST_USD=${Number(policy.max_paid_api_cost_usd).toFixed(2)}</code>
          </div>
          <div>
            <b>Disabled providers:</b>{" "}
            {disabledProviders.length > 0 ? disabledProviders.map((d) => d.provider).join(", ") : "None"}
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-slate-900">Centralized LLM Configuration</h2>
          <div><b>Mode:</b> {llm.configured_mode || "disabled"}</div>
          <div><b>Primary (Local Ollama):</b> {llm.ollama_model || "-"} ({llm.ollama_base_url || "-"})</div>
          <div>
            <b>Secondary (Groq Free Tier):</b> {llm.groq_primary_model || "-"} / {llm.groq_secondary_model || "-"} (
            {llm.groq_free_tier_enabled === false ? "Disabled" : llm.groq_configured ? "Key Set" : "No Key"})
          </div>
          <div><b>Final Fallback:</b> Deterministic Python extraction &amp; scoring</div>
          <div className="break-all"><b>Active Fallback Chain:</b> {JSON.stringify(llm.fallback_chain || [])}</div>
          {llm.last_fallback_reason && (
            <div className="rounded bg-amber-50 px-2 py-1 text-amber-900">
              <b>Last Fallback Reason:</b> {llm.last_fallback_reason}
            </div>
          )}
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-slate-900">Cache &amp; Monthly Usage ({usageData?.month || "-"})</h2>
          <div><b>Total Cached Fetches (Neon):</b> {usageData?.cache?.total_entries ?? 0}</div>
          <div><b>Active Unexpired Cache Entries:</b> {usageData?.cache?.active_entries ?? 0}</div>
          <div><b>Monthly Cache Hits Served:</b> {totalCacheHits}</div>
          <div><b>Monthly Live External Calls:</b> {totalLiveCalls}</div>
        </div>
      </div>

      {health.data && (
        <section aria-label="Queue and Background Worker Infrastructure" className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">Queue &amp; Background Worker Infrastructure</h2>
              <p className="text-xs text-slate-500">Separated from external research providers. Reports live Redis, Celery worker, and outbox connectivity.</p>
            </div>
            <div className="flex items-center gap-2">
              <span className={`rounded px-2 py-0.5 text-xs font-semibold ${health.data.queue_healthy ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"}`}>
                {health.data.queue_healthy ? "QUEUE HEALTHY" : "QUEUE DEGRADED"}
              </span>
              <button
                type="button"
                onClick={() => recoverMutation.mutate()}
                disabled={recoverMutation.isPending}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                {recoverMutation.isPending ? "Recovering..." : "Retry Outbox Dispatch"}
              </button>
            </div>
          </div>
          {recoverMutation.isError && (
            <div className="rounded bg-rose-50 p-2 text-xs text-rose-700">{(recoverMutation.error as Error).message}</div>
          )}
          <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg bg-slate-50 p-3">
              <div className="text-slate-500">Database</div>
              <div className="mt-1 font-semibold text-slate-900">{health.data.database ? "Connected" : "Unavailable"}</div>
            </div>
            <div className="rounded-lg bg-slate-50 p-3">
              <div className="text-slate-500">Redis &amp; Broker</div>
              <div className="mt-1 font-semibold text-slate-900">{health.data.broker.ok ? "Connected (PONG)" : health.data.broker.detail}</div>
              <div className="text-[11px] text-slate-500">Result backend: {health.data.result_backend.ok ? "OK" : health.data.result_backend.detail}</div>
            </div>
            <div className="rounded-lg bg-slate-50 p-3">
              <div className="text-slate-500">Celery Worker</div>
              <div className="mt-1 font-semibold text-slate-900">{health.data.worker.detail}</div>
              <div className="text-[11px] text-slate-500">
                Active: {health.data.worker.active_tasks} · Reserved: {health.data.worker.reserved_tasks}
                {health.data.worker.required_tasks_registered !== null &&
                health.data.worker.required_tasks_registered !== undefined
                  ? ` · Tasks: ${health.data.worker.required_tasks_registered ? "Registered" : "Missing"}`
                  : ""}
              </div>
            </div>
            <div className="rounded-lg bg-slate-50 p-3">
              <div className="text-slate-500">Outbox Backlog</div>
              <div className="mt-1 font-semibold text-slate-900">Pending: {health.data.outbox.pending} · Failed: {health.data.outbox.failed}</div>
              <div className="text-[11px] text-slate-500">
                Waiting jobs: {health.data.outbox.waiting_for_worker ?? 0}
                {health.data.outbox.oldest_pending_age_seconds !== null && health.data.outbox.oldest_pending_age_seconds !== undefined
                  ? ` · Oldest: ${Math.round(health.data.outbox.oldest_pending_age_seconds)}s`
                  : ""}
                {health.data.outbox.last_dispatched_at
                  ? ` · Last OK: ${new Date(health.data.outbox.last_dispatched_at).toLocaleTimeString()}`
                  : ""}
              </div>
            </div>
          </div>
        </section>
      )}

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase text-slate-500">
            <tr>
              <th className="px-4 py-3">Provider</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3">Quota Policy</th>
              <th className="px-4 py-3">Monthly Used / Remaining</th>
              <th className="px-4 py-3">Daily Used / Remaining</th>
              <th className="px-4 py-3">Cache Hits</th>
              <th className="px-4 py-3">Latency</th>
              <th className="px-4 py-3">Detail / Fallback Reason</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(provData?.providers || []).map((p) => (
              <tr key={p.provider}>
                <td className="px-4 py-3 font-medium text-slate-900">
                  <div>{p.provider}</div>
                  {p.capability && (
                    <div className="text-[11px] font-normal text-slate-500">
                      {p.capability} · {p.cost_policy || "free"}
                    </div>
                  )}
                </td>
                <td className="px-4 py-3">
                  <span className={`rounded px-2 py-0.5 text-xs font-semibold ${statusBadgeClass(p.status)}`}>
                    {p.status}
                  </span>
                  {p.circuit_state === "OPEN" && (
                    <div className="mt-1 text-[10px] font-semibold text-rose-700">CIRCUIT OPEN</div>
                  )}
                </td>
                <td className="px-4 py-3 text-xs text-slate-600">{p.monthly_limit_meaning}</td>
                <td className="px-4 py-3 text-xs font-mono">
                  {p.monthly_used} / {p.monthly_remaining ?? "∞"}
                </td>
                <td className="px-4 py-3 text-xs font-mono">
                  {p.daily_used ?? 0} / {p.daily_remaining ?? "∞"}
                </td>
                <td className="px-4 py-3 text-xs font-mono">{p.cache_hits ?? 0}</td>
                <td className="px-4 py-3 text-xs text-slate-500">{p.latency_ms !== null && p.latency_ms !== undefined ? `${p.latency_ms}ms` : "-"}</td>
                <td className="px-4 py-3 text-xs text-slate-500">
                  <div>{p.disabled_reason || p.detail || "-"}</div>
                  {p.fallback_reason && p.fallback_reason !== (p.disabled_reason || p.detail) && (
                    <div className="mt-0.5 text-[11px] text-amber-800">Fallback: {p.fallback_reason}</div>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};
