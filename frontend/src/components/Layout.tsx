import React, { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Briefcase,
  ClipboardCheck,
  FileText,
  GitCompare,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Search,
  Server,
  Settings,
  ShieldCheck,
  Users,
} from "lucide-react";
import { api, ApiError, getAuthToken, setAuthToken } from "../lib/api";
import { LoginWelcome } from "./BrandLoader";
import { LoginScreen } from "./LoginScreen";
import { PageLoader } from "./PageLoader";

const navItems = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/leads", label: "Leads Intake", icon: Users },
  { to: "/progress", label: "Research Progress", icon: Activity },
  { to: "/evidence", label: "Evidence Explorer", icon: Search },
  { to: "/conflicts", label: "Conflicts", icon: GitCompare },
  { to: "/opportunities", label: "VE Opportunities", icon: Briefcase },
  { to: "/review-queue", label: "Review Queue", icon: ClipboardCheck },
  { to: "/reports", label: "Reports", icon: FileText },
  { to: "/providers", label: "Providers & LLM", icon: Server },
  { to: "/settings", label: "Settings", icon: Settings },
];

export const Layout: React.FC = () => {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [hasToken, setHasToken] = useState(Boolean(getAuthToken()));
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const [tokenInput, setTokenInput] = useState(getAuthToken());
  const [showAuthModal, setShowAuthModal] = useState(false);
  const [welcome, setWelcome] = useState<"verify" | "show" | null>(null);

  const { data: me, isFetching, isError, error } = useQuery({
    queryKey: ["auth-me"],
    queryFn: api.getMe,
    retry: false,
    enabled: hasToken,
  });
  const showWelcome = welcome === "show";
  const enteringWorkspace = showWelcome || (welcome === "verify" && !isError);

  useEffect(() => {
    if (welcome === "verify" && me && !isFetching && !isError) setWelcome("show");
  }, [welcome, me, isFetching, isError]);

  useEffect(() => {
    if (!showWelcome) return;
    void qc.prefetchQuery({ queryKey: ["dashboard-stats"], queryFn: api.getDashboardStats });
    const timer = window.setTimeout(() => setWelcome(null), 1100);
    return () => window.clearTimeout(timer);
  }, [qc, showWelcome]);

  useEffect(() => {
    if (isError && error instanceof ApiError && error.status === 401) {
      setAuthToken("");
      setHasToken(false);
      setWelcome(null);
      setSessionNotice("Your session expired or is invalid. Please sign in again.");
      qc.clear();
    }
  }, [isError, error, qc]);

  const handleAuthenticated = (token: string, verified = false) => {
    setAuthToken(token);
    setTokenInput(token);
    setHasToken(true);
    setSessionNotice(null);
    setWelcome(verified ? "show" : "verify");
    qc.invalidateQueries();
    navigate("/");
  };

  const handleLogout = () => {
    // Start revocation while the authenticated request can still read the token.
    void api.logout().catch(() => {});
    setWelcome(null);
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
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900 lg:flex-row">
      <aside inert={showWelcome} className="flex w-full shrink-0 flex-col border-b border-slate-200 bg-white lg:w-64 lg:border-r lg:border-b-0">
        <div className="flex items-center gap-2.5 border-b border-slate-200 px-5 py-4">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <div className="text-sm font-bold tracking-tight text-slate-900">VE Lead Intelligence</div>
            <div className="text-[11px] text-slate-500">Verification &amp; Triage</div>
          </div>
        </div>

        <nav className="flex min-w-0 flex-1 gap-1 overflow-x-auto px-3 py-2 lg:flex-col lg:py-4">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) =>
                `flex shrink-0 items-center gap-2 whitespace-nowrap rounded-lg px-3 py-2 text-sm font-medium transition ${
                  isActive ? "bg-indigo-50 text-indigo-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`
              }
            >
              <item.icon className="h-4 w-4" />
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="flex items-center justify-between gap-3 border-t border-slate-200 p-3 lg:block lg:space-y-2 lg:p-4">
          <div className="flex min-w-0 items-center justify-between gap-2 text-xs">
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

      <main inert={enteringWorkspace} className="relative min-h-64 min-w-0 flex-1 p-4 sm:p-6">
        {!enteringWorkspace && (
          <Suspense fallback={<PageLoader />}>
            <Outlet />
          </Suspense>
        )}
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
      {showWelcome && <LoginWelcome />}
    </div>
  );
};
