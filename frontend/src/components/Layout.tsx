import React, { useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ClipboardCheck,
  FileText,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Server,
  ShieldCheck,
  Users,
} from "lucide-react";
import { api, ApiError, getAuthToken, setAuthToken } from "../lib/api";
import { LoginScreen } from "./LoginScreen";

const navItems = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/leads", label: "Leads Intake", icon: Users },
  { to: "/review-queue", label: "Review Queue", icon: ClipboardCheck },
  { to: "/progress", label: "Research Progress", icon: Activity },
  { to: "/reports", label: "Reports", icon: FileText },
  { to: "/providers", label: "Providers & LLM", icon: Server },
];

export const Layout: React.FC = () => {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [hasToken, setHasToken] = useState(Boolean(getAuthToken()));
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const [tokenInput, setTokenInput] = useState(getAuthToken());
  const [showAuthModal, setShowAuthModal] = useState(false);

  const { data: me, isError, error } = useQuery({
    queryKey: ["auth-me"],
    queryFn: api.getMe,
    retry: false,
    enabled: hasToken,
  });

  useEffect(() => {
    if (isError && error instanceof ApiError && error.status === 401) {
      setAuthToken("");
      setHasToken(false);
      setSessionNotice("Your session expired or is invalid. Please sign in again.");
      qc.clear();
    }
  }, [isError, error, qc]);

  const handleAuthenticated = (token: string) => {
    setAuthToken(token);
    setTokenInput(token);
    setHasToken(true);
    setSessionNotice(null);
    qc.invalidateQueries();
    navigate("/");
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } catch {
      // Clear local session regardless if token already expired
    }
    setAuthToken("");
    setTokenInput("");
    setHasToken(false);
    setSessionNotice(null);
    qc.clear();
  };

  const handleSaveToken = (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenInput.trim()) return;
    handleAuthenticated(tokenInput);
    setShowAuthModal(false);
  };

  if (!hasToken) {
    return <LoginScreen sessionNotice={sessionNotice} onAuthenticated={handleAuthenticated} />;
  }

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <aside className="flex w-64 flex-col border-r border-slate-200 bg-white">
        <div className="flex items-center gap-2.5 border-b border-slate-200 px-5 py-4">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-slate-900">VE Lead Intelligence</div>
            <div className="text-[11px] text-slate-500">Verification &amp; Triage</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 px-3 py-4">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${
                  isActive ? "bg-indigo-50 text-indigo-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`
              }
            >
              <item.icon className="h-4 w-4" />
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-slate-200 p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="truncate font-medium text-slate-700">{me ? me.full_name : "Loading..."}</span>
            {me && (
              <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-indigo-700">
                {me.role}
              </span>
            )}
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setShowAuthModal(true)}
              className="flex flex-1 items-center justify-center gap-1 rounded-md border border-slate-300 bg-white px-2 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <KeyRound className="h-3.5 w-3.5" />
              PAT
            </button>
            <button
              type="button"
              onClick={handleLogout}
              className="flex flex-1 items-center justify-center gap-1 rounded-md border border-rose-200 bg-rose-50 px-2 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100"
            >
              <LogOut className="h-3.5 w-3.5" />
              Logout
            </button>
          </div>
        </div>
      </aside>

      <main className="flex-1 overflow-y-auto p-6">
        <Outlet />
      </main>

      {showAuthModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-xl">
            <h3 className="mb-2 text-base font-semibold">Switch Personal Access Token</h3>
            <p className="mb-4 text-xs text-slate-500">Optional PAT override for API integration testing.</p>
            <form onSubmit={handleSaveToken} className="space-y-3">
              <input
                type="password"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                placeholder="Paste PAT..."
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowAuthModal(false)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm text-slate-700"
                >
                  Cancel
                </button>
                <button type="submit" className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-semibold text-white">
                  Apply
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
