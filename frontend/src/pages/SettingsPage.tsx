import React from "react";
import { useQuery } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { api } from "../lib/api";
import { PageLoader } from "../components/PageLoader";

export const SettingsPage: React.FC = () => {
  const meQuery = useQuery({ queryKey: ["auth-me"], queryFn: api.getMe });
  const authConfig = useQuery({ queryKey: ["auth-config"], queryFn: api.getAuthConfig });
  const providers = useQuery({ queryKey: ["providers"], queryFn: api.getProviders });

  if (meQuery.isLoading) return <PageLoader label="Loading application settings..." />;

  const policy = providers.data?.policy;

  return (
    <div className="min-w-0 space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Application Settings</h1>
        <p className="text-sm text-slate-500">
          Non-secret runtime configuration, access control profile, and free-only compliance posture.
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-5">
          <h2 className="mb-3 text-base font-semibold text-slate-900">Current Session &amp; RBAC</h2>
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between">
              <dt className="text-slate-500">User</dt>
              <dd className="font-medium text-slate-900">{meQuery.data?.full_name || "—"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-500">Email</dt>
              <dd className="font-medium text-slate-900">{meQuery.data?.email || "—"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-500">Role</dt>
              <dd className="rounded bg-indigo-50 px-2 py-0.5 text-xs font-semibold uppercase text-indigo-700">
                {meQuery.data?.role || "viewer"}
              </dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-500">Demo Sign-In</dt>
              <dd className="font-medium text-slate-900">{authConfig.data?.demo_mode ? "Enabled" : "Disabled"}</dd>
            </div>
          </dl>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-5">
          <div className="mb-3 flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            <h2 className="text-base font-semibold text-slate-900">Free-Only &amp; Privacy Guardrails</h2>
          </div>
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between">
              <dt className="text-slate-500">Free-Only Mode</dt>
              <dd className="font-semibold text-emerald-700">{policy?.free_only_mode ?? true ? "Enforced" : "Off"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-500">Paid Providers</dt>
              <dd className="font-medium text-slate-900">{policy?.allow_paid_providers ? "Allowed" : "Blocked ($0.00 cap)"}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-slate-500">Credential Exposure</dt>
              <dd className="font-medium text-slate-900">Server-side only (never exposed to client)</dd>
            </div>
          </dl>
        </section>
      </div>
    </div>
  );
};
