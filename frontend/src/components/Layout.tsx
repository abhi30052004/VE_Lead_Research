import React, { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate, useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  FileText,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Search,
  ShieldCheck,
  Users,
} from "lucide-react";
import { Dialog } from "./Dialog";
import { api, ApiError, getAuthToken, setAuthToken } from "../lib/api";
import { LoginWelcome } from "./BrandLoader";
import { LoginScreen } from "./LoginScreen";
import { PageLoader } from "./PageLoader";

const navItems = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/leads", label: "Leads & Research", icon: Users },
  { to: "/evidence", label: "Evidence Explorer", icon: Search },
  { to: "/reports", label: "Reports", icon: FileText },
];

export const Layout: React.FC = () => {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [hasToken, setHasToken] = useState(Boolean(getAuthToken()));
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const [tokenInput, setTokenInput] = useState(getAuthToken());
  const [showAuthModal, setShowAuthModal] = useState(false);
  const [welcome, setWelcome] = useState<"verify" | "show" | null>(null);

  const { data: authConfig } = useQuery({
    queryKey: ["auth-config"],
    queryFn: api.getAuthConfig,
    staleTime: 60_000,
    retry: false,
  });
  const envName = authConfig?.app_env ?? (import.meta.env.DEV ? "development" : "production");
  const isProdEnv = envName === "production";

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
    <div className="app-shell flex min-h-screen flex-col text-slate-900 lg:flex-row">
      <a href="#main-content" className="skip-link">Skip to content</a>
      <aside inert={showWelcome} data-collapsed={sidebarCollapsed} className="app-sidebar flex w-full shrink-0 flex-col border-b border-slate-200/90 bg-white lg:border-r lg:border-b-0">
        <div className="sidebar-header flex items-center gap-2.5 border-b border-slate-200/80 px-3.5 py-3.5">
          <div className="sidebar-brand-icon flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-600 to-indigo-700 text-white shadow-sm shadow-indigo-600/20">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div className="sidebar-brand min-w-0 flex-1 overflow-hidden">
            <div className="truncate text-[13.5px] font-bold leading-snug tracking-tight text-slate-900">
              VE Lead Intelligence
            </div>
            <div className="mt-0.5 flex items-center gap-1.5 text-[11px] font-medium text-slate-500">
              <span className="truncate">Verification &amp; Triage</span>
              <span
                title={`Environment: ${envName}`}
                className={`shrink-0 rounded-full px-1.5 py-px text-[9px] font-bold uppercase tracking-wider ring-1 ring-inset ${
                  isProdEnv
                    ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
                    : "bg-amber-50 text-amber-800 ring-amber-200/80"
                }`}
              >
                {isProdEnv ? "PROD" : "DEV"}
              </span>
            </div>
          </div>
          <button type="button" className="sidebar-toggle ml-auto lg:hidden" aria-label={menuOpen ? "Close navigation" : "Open navigation"} aria-expanded={menuOpen} aria-controls="sidebar-content" onClick={() => setMenuOpen(v => !v)}>
            <span className="hamburger" data-open={menuOpen} aria-hidden="true"><span /><span /><span /></span>
          </button>
          <button type="button" className="sidebar-toggle ml-auto hidden lg:inline-flex" aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"} title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!sidebarCollapsed} aria-controls="sidebar-content" onClick={() => setSidebarCollapsed(v => !v)}>
            {sidebarCollapsed ? <ChevronRight className="h-4 w-4" strokeWidth={2.25} aria-hidden="true" /> : <ChevronLeft className="h-4 w-4" strokeWidth={2.25} aria-hidden="true" />}
          </button>
        </div>

        <div id="sidebar-content" className="sidebar-content" data-open={menuOpen}>
        <div className="sidebar-content-inner">
        <nav id="workspace-navigation" aria-label="Main navigation" className="flex min-w-0 flex-1 flex-col gap-1 overflow-y-auto px-3 py-4">
          <p className="sidebar-section px-3 pb-1.5 text-[10px] font-bold uppercase tracking-[0.16em] text-slate-500">Workspace</p>
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              aria-label={item.label}
              title={sidebarCollapsed ? item.label : undefined}
              onClick={() => setMenuOpen(false)}
              end={item.to === "/"}
              className={({ isActive }) =>
                `flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-xl px-3 py-2 text-[13.5px] font-medium transition ${
                  isActive ? "bg-indigo-50 text-indigo-700 font-semibold" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`
              }
            >
              <item.icon className="h-4 w-4 shrink-0" />
              <span className="sidebar-label">{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer flex items-center justify-between gap-3 border-t border-slate-200/80 bg-slate-50/60 p-3 lg:block lg:space-y-2.5">
          <div className="sidebar-user flex min-w-0 items-center justify-between gap-2 rounded-xl border border-slate-200/70 bg-white px-2.5 py-2 text-xs">
            <span className="truncate font-semibold text-slate-700">{me ? me.full_name : "Loading..."}</span>
            {me && (
              <span className="shrink-0 rounded-md bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-indigo-700">
                {me.role}
              </span>
            )}
          </div>
          <div className="sidebar-actions flex gap-2">
            <button
              type="button"
              aria-label="PAT"
              title="Switch Personal Access Token"
              onClick={() => setShowAuthModal(true)}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50"
            >
              <KeyRound className="h-3.5 w-3.5" />
              <span className="sidebar-label">PAT</span>
            </button>
            <button
              type="button"
              aria-label="Logout"
              title="Logout"
              onClick={handleLogout}
              className="flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-rose-200/80 bg-rose-50/80 px-2.5 py-1.5 text-xs font-medium text-rose-700 transition hover:bg-rose-100"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="sidebar-label">Logout</span>
            </button>
          </div>
        </div>
        </div>
        </div>
      </aside>

      <main id="main-content" tabIndex={-1} inert={enteringWorkspace} className="app-main relative min-h-64 min-w-0 flex-1 p-4 sm:p-6 lg:p-8">
        <div className="workspace-breadcrumb mb-7 flex items-center gap-2 text-xs text-slate-500"><ShieldCheck className="h-3.5 w-3.5" /><span>Workspace</span><span aria-hidden="true">/</span><span className="font-medium text-slate-700">{navItems.find(item => item.to === pathname)?.label || "Research detail"}</span></div>
        {!enteringWorkspace && (
          <Suspense fallback={<PageLoader />}>
            <Outlet />
          </Suspense>
        )}
      </main>

      {showAuthModal && (
        <Dialog titleId="token-dialog-title" onClose={() => setShowAuthModal(false)}>
            <h2 id="token-dialog-title" className="mb-2 text-base font-semibold">Switch Personal Access Token</h2>
            <p className="mb-4 text-xs text-slate-500">Optional PAT override for API integration testing.</p>
            <form onSubmit={handleSaveToken} className="space-y-3">
              <input
                aria-label="Personal Access Token"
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
        </Dialog>
      )}
      {showWelcome && <LoginWelcome />}
    </div>
  );
};
