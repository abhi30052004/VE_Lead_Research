import React, { useState } from "react";
import { Navigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  KeyRound,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  UserCheck,
  UserX,
  Users,
} from "lucide-react";
import { api, ApiError, type AdminUserItem } from "../lib/api";
import { useAuth } from "../contexts/AuthContext";
import { PageLoader } from "../components/PageLoader";

function formatDate(iso?: string | null): string {
  if (!iso) return "Never";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export const AdminUsersPage: React.FC = () => {
  const { user } = useAuth();
  const qc = useQueryClient();
  const [tab, setTab] = useState<"users" | "activity" | "settings">("users");
  const [banner, setBanner] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  if (user && user.role !== "admin") {
    return <Navigate to="/" replace />;
  }

  const usersQuery = useQuery({
    queryKey: ["admin-users"],
    queryFn: ({ signal }) => api.listUsers({ signal }),
  });

  const auditQuery = useQuery({
    queryKey: ["admin-audit-logs"],
    queryFn: ({ signal }) => api.listAuditLogs(undefined, { signal }),
    enabled: tab === "activity",
  });

  const settingsQuery = useQuery({
    queryKey: ["admin-settings"],
    queryFn: ({ signal }) => api.getAdminSettings({ signal }),
    enabled: tab === "settings",
  });

  const providersQuery = useQuery({
    queryKey: ["admin-providers"],
    queryFn: ({ signal }) => api.listProviders({ signal }),
    enabled: tab === "settings",
  });

  const refreshUsers = () => {
    void qc.invalidateQueries({ queryKey: ["admin-users"] });
    void qc.invalidateQueries({ queryKey: ["admin-audit-logs"] });
  };

  const toggleActiveMutation = useMutation({
    mutationFn: (target: AdminUserItem) =>
      target.is_active ? api.deactivateUser(target.id) : api.activateUser(target.id),
    onSuccess: (_res, target) => {
      setBanner({
        type: "ok",
        text: `${target.full_name} has been ${target.is_active ? "deactivated" : "activated"}.`,
      });
      refreshUsers();
    },
    onError: (err) => {
      setBanner({ type: "err", text: err instanceof ApiError ? err.message : "Action failed." });
    },
  });

  const verifyEmailMutation = useMutation({
    mutationFn: (target: AdminUserItem) => api.verifyUserEmail(target.id),
    onSuccess: (_res, target) => {
      setBanner({ type: "ok", text: `Marked ${target.email} as verified.` });
      refreshUsers();
    },
    onError: (err) => {
      setBanner({ type: "err", text: err instanceof ApiError ? err.message : "Action failed." });
    },
  });

  const revokeSessionsMutation = useMutation({
    mutationFn: (target: AdminUserItem) => api.revokeUserSessions(target.id),
    onSuccess: (res, target) => {
      setBanner({
        type: "ok",
        text: `Revoked ${res.revoked_sessions} session(s) for ${target.email}.`,
      });
      refreshUsers();
    },
    onError: (err) => {
      setBanner({ type: "err", text: err instanceof ApiError ? err.message : "Could not revoke sessions." });
    },
  });

  const deleteUserMutation = useMutation({
    mutationFn: (target: AdminUserItem) => api.deleteUser(target.id),
    onSuccess: (_res, target) => {
      setBanner({ type: "ok", text: `Deleted account ${target.email}.` });
      refreshUsers();
    },
    onError: (err) => {
      setBanner({ type: "err", text: err instanceof ApiError ? err.message : "Could not delete account." });
    },
  });

  return (
    <div className="min-w-0 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">User Management &amp; Administration</h1>
          <p className="text-sm text-slate-500">
            Manage registered users, session revocations, email verification status, audit activity, and system configuration.
          </p>
        </div>

        <div className="flex rounded-xl border border-slate-200 bg-white p-1 text-xs font-semibold">
          <button
            type="button"
            onClick={() => setTab("users")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${
              tab === "users" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Users className="h-3.5 w-3.5" /> Users
          </button>
          <button
            type="button"
            onClick={() => setTab("activity")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${
              tab === "activity" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Activity className="h-3.5 w-3.5" /> Activity
          </button>
          <button
            type="button"
            onClick={() => setTab("settings")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 transition ${
              tab === "settings" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-50"
            }`}
          >
            <Settings className="h-3.5 w-3.5" /> Settings &amp; Providers
          </button>
        </div>
      </div>

      {banner && (
        <div
          role={banner.type === "err" ? "alert" : "status"}
          className={`flex items-start gap-2 rounded-xl border px-4 py-3 text-xs ${
            banner.type === "err"
              ? "border-rose-200 bg-rose-50 text-rose-700"
              : "border-emerald-200 bg-emerald-50 text-emerald-800"
          }`}
        >
          {banner.type === "err" ? <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" /> : <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />}
          <span>{banner.text}</span>
        </div>
      )}

      {tab === "users" && (
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
          {usersQuery.isLoading ? (
            <div className="relative min-h-48">
              <PageLoader label="Loading users..." />
            </div>
          ) : usersQuery.isError ? (
            <div role="alert" className="p-6 text-sm text-rose-700">
              Failed to load users: {(usersQuery.error as Error).message}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                  <tr>
                    <th className="px-4 py-3">User</th>
                    <th className="px-4 py-3">Role</th>
                    <th className="px-4 py-3">Status</th>
                    <th className="px-4 py-3">Email Verification</th>
                    <th className="px-4 py-3">Registered</th>
                    <th className="px-4 py-3">Last Login</th>
                    <th className="px-4 py-3">Submitted Leads</th>
                    <th className="px-4 py-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(usersQuery.data || []).map((u) => (
                    <tr key={u.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-3">
                        <div className="font-semibold text-slate-900">{u.full_name}</div>
                        <div className="text-slate-500">{u.email}</div>
                        {u.username && <div className="text-[11px] text-slate-400">@{u.username}</div>}
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-semibold ${
                            u.role === "admin" ? "bg-indigo-50 text-indigo-700" : "bg-slate-100 text-slate-700"
                          }`}
                        >
                          {u.role === "admin" && <ShieldCheck className="h-3 w-3" />}
                          {u.role === "admin" ? "Administrator" : "User"}
                        </span>
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 font-semibold ${
                            u.is_active ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"
                          }`}
                        >
                          {u.is_active ? "Active" : "Deactivated"}
                        </span>
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 font-semibold ${
                            u.is_email_verified ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800"
                          }`}
                        >
                          {u.is_email_verified ? "Verified" : "Pending"}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-slate-600">{formatDate(u.created_at)}</td>
                      <td className="px-4 py-3 text-slate-600">{formatDate(u.last_login_at)}</td>
                      <td className="px-4 py-3 font-semibold text-slate-900">
                        {u.total_leads}
                        <span className="ml-1 font-normal text-slate-400">({u.active_sessions} active)</span>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap justify-end gap-1.5">
                          {!u.is_email_verified && (
                            <button
                              type="button"
                              onClick={() => verifyEmailMutation.mutate(u)}
                              className="rounded-md border border-slate-200 bg-white px-2 py-1 font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Verify Email
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => revokeSessionsMutation.mutate(u)}
                            title="Revoke active sessions"
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 font-medium text-slate-700 hover:bg-slate-50"
                          >
                            <KeyRound className="h-3 w-3" /> Revoke Sessions
                          </button>
                          {u.is_protected_admin || u.role === "admin" ? (
                            <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-2 py-1 text-[11px] font-medium text-slate-500">
                              <ShieldAlert className="h-3 w-3" /> Protected
                            </span>
                          ) : (
                            <>
                              <button
                                type="button"
                                onClick={() => toggleActiveMutation.mutate(u)}
                                className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 font-medium ${
                                  u.is_active
                                    ? "border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100"
                                    : "border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                                }`}
                              >
                                {u.is_active ? <UserX className="h-3 w-3" /> : <UserCheck className="h-3 w-3" />}
                                {u.is_active ? "Deactivate" : "Activate"}
                              </button>
                              <button
                                type="button"
                                aria-label={`Delete ${u.email}`}
                                onClick={() => deleteUserMutation.mutate(u)}
                                className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-rose-50 px-2 py-1 font-medium text-rose-700 hover:bg-rose-100"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === "activity" && (
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xs">
          {auditQuery.isLoading ? (
            <div className="relative min-h-48">
              <PageLoader label="Loading audit activity..." />
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wider text-slate-600">
                  <tr>
                    <th className="px-4 py-3">Timestamp</th>
                    <th className="px-4 py-3">Action</th>
                    <th className="px-4 py-3">Actor</th>
                    <th className="px-4 py-3">Target</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(auditQuery.data || []).map((log) => (
                    <tr key={log.id}>
                      <td className="px-4 py-2.5 text-slate-500">{formatDate(log.created_at)}</td>
                      <td className="px-4 py-2.5 font-semibold text-slate-900">{log.action}</td>
                      <td className="px-4 py-2.5 text-slate-700">{log.actor}</td>
                      <td className="px-4 py-2.5 text-slate-500">
                        {log.target_type}:{log.target_id}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {tab === "settings" && (
        <div className="grid gap-6 lg:grid-cols-2">
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
            <h2 className="text-base font-semibold text-slate-900">Security &amp; Email Configuration</h2>
            {settingsQuery.data ? (
              <dl className="mt-4 space-y-2 text-xs">
                <div className="flex justify-between gap-4 border-b border-slate-100 py-1.5">
                  <dt className="text-slate-500">Environment</dt>
                  <dd className="font-semibold text-slate-900">{settingsQuery.data.app_env}</dd>
                </div>
                <div className="flex justify-between gap-4 border-b border-slate-100 py-1.5">
                  <dt className="text-slate-500">Access Token TTL</dt>
                  <dd className="font-semibold text-slate-900">{settingsQuery.data.access_token_ttl_minutes} min</dd>
                </div>
                <div className="flex justify-between gap-4 border-b border-slate-100 py-1.5">
                  <dt className="text-slate-500">Refresh Session TTL (Remember me)</dt>
                  <dd className="font-semibold text-slate-900">{settingsQuery.data.refresh_token_ttl_days} days</dd>
                </div>
                <div className="flex justify-between gap-4 border-b border-slate-100 py-1.5">
                  <dt className="text-slate-500">SMTP Email Delivery</dt>
                  <dd className="font-semibold text-slate-900">
                    {settingsQuery.data.email_delivery_configured ? `Configured (${settingsQuery.data.smtp_host})` : "Not configured"}
                  </dd>
                </div>
                <div className="flex justify-between gap-4 py-1.5">
                  <dt className="text-slate-500">Free-Only Provider Policy</dt>
                  <dd className="font-semibold text-slate-900">{settingsQuery.data.free_only_mode ? "Enforced" : "Off"}</dd>
                </div>
              </dl>
            ) : (
              <p className="mt-4 text-xs text-slate-500">Loading settings...</p>
            )}
          </section>

          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
            <h2 className="text-base font-semibold text-slate-900">Research Provider Status</h2>
            {providersQuery.data ? (
              <ul className="mt-4 divide-y divide-slate-100 text-xs">
                {(providersQuery.data.providers || []).map((p: any) => (
                  <li key={p.provider} className="flex items-center justify-between py-2">
                    <span className="font-medium text-slate-800">{p.provider}</span>
                    <span className="rounded-md bg-slate-100 px-2 py-0.5 font-semibold text-slate-700">{p.status}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-4 text-xs text-slate-500">Loading provider status...</p>
            )}
          </section>
        </div>
      )}
    </div>
  );
};
