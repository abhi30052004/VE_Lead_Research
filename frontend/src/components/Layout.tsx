import React, { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate, useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  FileText,
  LayoutDashboard,
  LogOut,
  Search,
  ShieldCheck,
  Users,
} from "lucide-react";
import { api, ApiError, setAuthToken, setCsrfToken, type LoginResponse, type UserInfo } from "../lib/api";
import { LoginScreen } from "./LoginScreen";
import { PageLoader } from "./PageLoader";

const SESSION_USER_KEY = "ve_session_user";

function readStoredUser(): UserInfo | undefined {
  try {
    const raw = window.sessionStorage.getItem(SESSION_USER_KEY);
    if (!raw) return undefined;
    const parsed = JSON.parse(raw) as Partial<UserInfo>;
    if (!parsed || typeof parsed.id !== "string" || typeof parsed.role !== "string" || typeof parsed.full_name !== "string") {
      return undefined;
    }
    return {
      id: parsed.id,
      email: typeof parsed.email === "string" ? parsed.email : "",
      full_name: parsed.full_name,
      role: parsed.role,
      is_active: parsed.is_active !== false,
    };
  } catch {
    return undefined;
  }
}

function saveStoredUser(user: UserInfo): void {
  try {
    const { csrf_token: _ignored, ...safeUser } = user;
    window.sessionStorage.setItem(SESSION_USER_KEY, JSON.stringify(safeUser));
  } catch {
    // Ignore storage quota or privacy-mode errors.
  }
}

function clearStoredUser(): void {
  try {
    window.sessionStorage.removeItem(SESSION_USER_KEY);
  } catch {
    // Ignore storage errors.
  }
}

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
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);
  const [signedOut, setSignedOut] = useState(false);

  const { data: me, isLoading, isError, error } = useQuery({
    queryKey: ["auth-me"],
    queryFn: ({ signal }) => api.getMe({ signal }),
    initialData: readStoredUser,
    initialDataUpdatedAt: 0,
    retry: false,
    enabled: !signedOut,
    staleTime: 5 * 60_000,
  });

  useEffect(() => {
    if (me) {
      saveStoredUser(me);
    }
    if (me?.csrf_token) {
      setCsrfToken(me.csrf_token);
    }
  }, [me]);

  useEffect(() => {
    if (isError && error instanceof ApiError && error.status === 401) {
      clearStoredUser();
      setAuthToken("");
      setCsrfToken("");
      setSignedOut(true);
      qc.removeQueries({ queryKey: ["auth-me"] });
    }
  }, [isError, error, qc]);

  const handleAuthenticated = ({ login }: { login: LoginResponse }) => {
    setSessionNotice(null);
    setSignedOut(false);
    setAuthToken("");
    setCsrfToken(login.csrf_token);
    saveStoredUser(login.user);
    qc.setQueryData(["auth-me"], login.user);
    navigate("/");
  };

  const handleLogout = () => {
    void api.logout().catch(() => {});
    clearStoredUser();
    setSignedOut(true);
    setAuthToken("");
    setCsrfToken("");
    setSessionNotice(null);
    qc.clear();
  };

  const prefetchRoute = (to: string) => {
    if (to === "/") {
      void qc.prefetchQuery({ queryKey: ["dashboard-stats"], queryFn: ({ signal }) => api.getDashboardStats({ signal }) });
    } else if (to === "/leads") {
      void import("../pages/LeadsPage");
      void qc.prefetchQuery({ queryKey: ["leads", "", "", "", 0], queryFn: ({ signal }) => api.listLeads({ limit: 50, offset: 0 }, { signal }) });
    } else if (to === "/evidence") {
      void import("../pages/EvidenceExplorerPage");
    } else if (to === "/reports") {
      void import("../pages/ReportsPage");
    }
  };

  const unauthorized = isError && error instanceof ApiError && error.status === 401;

  if (signedOut || unauthorized || (!me && isError)) {
    return <LoginScreen sessionNotice={sessionNotice} onAuthenticated={handleAuthenticated} />;
  }

  if (isLoading && !me) {
    return <div className="min-h-screen bg-slate-50" aria-busy="true" />;
  }

  return (
    <div className="app-shell flex min-h-screen flex-col text-slate-900 lg:flex-row">
      <a href="#main-content" className="skip-link">Skip to content</a>
      <aside data-collapsed={sidebarCollapsed} className="app-sidebar flex w-full shrink-0 flex-col border-b border-slate-200/90 bg-white lg:border-r lg:border-b-0">
        <div className="sidebar-header flex items-center gap-2.5 border-b border-slate-200/80 px-3.5 py-3.5">
          <div className="sidebar-brand-icon flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-600 to-indigo-700 text-white shadow-sm shadow-indigo-600/20">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div className="sidebar-brand min-w-0 flex-1 overflow-hidden">
            <div className="truncate text-[13.5px] font-bold leading-snug tracking-tight text-slate-900">
              VE Lead Intelligence
            </div>
            <div className="mt-0.5 truncate text-[11px] font-medium text-slate-500">
              Verification &amp; Triage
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
              onMouseEnter={() => prefetchRoute(item.to)}
              onFocus={() => prefetchRoute(item.to)}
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

      <main id="main-content" tabIndex={-1} className="app-main relative min-h-64 min-w-0 flex-1 p-4 sm:p-6 lg:p-8">
        <div className="workspace-breadcrumb mb-7 flex items-center gap-2 text-xs text-slate-500"><ShieldCheck className="h-3.5 w-3.5" /><span>Workspace</span><span aria-hidden="true">/</span><span className="font-medium text-slate-700">{navItems.find(item => item.to === pathname)?.label || "Research detail"}</span></div>
        <Suspense fallback={<PageLoader />}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  );
};
