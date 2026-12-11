import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity } from "lucide-react";
import { api } from "../lib/api";
import { PageLoader } from "../components/PageLoader";

export const ProvidersAdminPage: React.FC = () => {
  const qc = useQueryClient();

  const { data: provData, isLoading } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: usageData } = useQuery({
    queryKey: ["providers-usage"],
    queryFn: api.getProvidersUsage,
  });

  const probeMutation = useMutation({
    mutationFn: api.probeProvidersHealth,
    onSuccess: (res) => {
      qc.setQueryData(["providers"], res);
      qc.invalidateQueries({ queryKey: ["providers-usage"] });
    },
  });

  if (isLoading) return <PageLoader label="Loading provider status..." />;

  const llm = provData?.llm || {};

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
    return "bg-rose-50 text-rose-700";
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Providers, Quotas & LLM Administration</h1>
          <p className="text-sm text-slate-500">
            Free-first provider fallback configuration. Monthly limit of <code>0</code> means explicitly disabled.
          </p>
        </div>

      {probeMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}
        <button
          type="button"
          onClick={() => probeMutation.mutate()}
          disabled={probeMutation.isPending}
          className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
        >
          <Activity className="h-4 w-4" />
          {probeMutation.isPending ? "Probing..." : "Run Live Health Probe"}
        </button>
      </div>

      {probeMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-slate-900">Centralized LLM Configuration</h2>
          <div><b>Mode:</b> {llm.configured_mode || "disabled"}</div>
          <div><b>Groq Primary:</b> {llm.groq_primary_model} ({llm.groq_configured ? "Key Set" : "No Key"})</div>
          <div><b>Groq Secondary:</b> {llm.groq_secondary_model}</div>
          <div><b>Ollama Fallback:</b> {llm.ollama_model} ({llm.ollama_base_url})</div>
          <div><b>Active Fallback Chain:</b> {JSON.stringify(llm.fallback_chain || [])}</div>
        </div>

      {probeMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-2 text-xs">
          <h2 className="text-sm font-semibold text-slate-900">Cache & Monthly Usage ({usageData?.month || "-"})</h2>
          <div><b>Total Cached Fetches:</b> {usageData?.cache?.total_entries ?? 0}</div>
          <div><b>Active Unexpired Cache Entries:</b> {usageData?.cache?.active_entries ?? 0}</div>
        </div>

      {probeMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}
      </div>

      {probeMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase text-slate-500">
            <tr>
              <th className="px-5 py-3">Provider</th>
              <th className="px-5 py-3">Status</th>
              <th className="px-5 py-3">Quota Policy</th>
              <th className="px-5 py-3">Monthly Used</th>
              <th className="px-5 py-3">Detail</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {(provData?.providers || []).map((p) => (
              <tr key={p.provider}>
                <td className="px-5 py-3 font-medium text-slate-900">{p.provider}</td>
                <td className="px-5 py-3">
                  <span className={`rounded px-2 py-0.5 text-xs font-semibold ${statusBadgeClass(p.status)}`}>
                    {p.status}
                  </span>
                </td>
                <td className="px-5 py-3 text-xs text-slate-600">{p.monthly_limit_meaning}</td>
                <td className="px-5 py-3 text-xs font-mono">{p.monthly_used}</td>
                <td className="px-5 py-3 text-xs text-slate-500">{p.detail || "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {probeMutation.isError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          Failed to probe provider health: {(probeMutation.error as Error)?.message || "Unknown error"}
        </div>
      )}
    </div>
  );
};
