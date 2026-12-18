import React, { Suspense, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  History,
  FileText,
  LayoutDashboard,
  LogOut,
  Moon,
  Search,
  ShieldCheck,
  Sun,
  UserCog,
  Users,
} from "lucide-react";
import veLogo from "../assets/ve-logo.png";
import { leadsQuery, prefetchLeads } from "../lib/leadsQuery";
import { api } from "../lib/api";
import { AuthProvider, useAuth, useOptionalAuth } from "../contexts/AuthContext";
import { useTheme } from "../contexts/ThemeContext";
import { Dialog } from "./Dialog";
import { LoginScreen } from "./LoginScreen";
import { StippleGradient } from "./reactbits/StippleGradient";

const navItems = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/leads", label: "Leads & Research", icon: Users },
  { to: "/history", label: "History", icon: History },
  { to: "/evidence", label: "Evidence Explorer", icon: Search },
  { to: "/reports", label: "Reports", icon: FileText },
];

const LayoutContent: React.FC = () => {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { user: me, status, sessionNotice, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const [menuOpen, setMenuOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [confirmLogout, setConfirmLogout] = useState(false);

  const handleAuthenticated = () => {
    navigate("/");
  };

  const handleLogout = () => {
    setConfirmLogout(true);
  };

  const prefetchRoute = (to: string) => {
    if (to === "/") {
      void qc.prefetchQuery({ queryKey: ["dashboard-stats"], queryFn: ({ signal }) => api.getDashboardStats({ signal }) });
    } else if (to === "/leads") {
      void import("../pages/LeadsPage");
      void qc.prefetchQuery(leadsQuery("active"));
    } else if (to === "/history") {
      void import("../pages/LeadHistoryPage");
      prefetchLeads(qc);
    } else if (to === "/evidence") {
      void import("../pages/EvidenceExplorerPage");
    } else if (to === "/reports") {
      void import("../pages/ReportsPage");
    }
  };

  if (status === "unauthenticated") {
    return <LoginScreen sessionNotice={sessionNotice} onAuthenticated={handleAuthenticated} />;
  }

  if (status === "loading" && !me) {
    return <div className="min-h-screen bg-slate-50" aria-busy="true" />;
  }

  return (
    <div className="app-shell flex min-h-screen flex-col text-slate-900 lg:flex-row">
      <a href="#main-content" className="skip-link">Skip to content</a>
      <aside data-collapsed={sidebarCollapsed} className="app-sidebar flex w-full shrink-0 flex-col border-b border-slate-200/90 bg-white lg:border-r lg:border-b-0">
        <div className="sidebar-header flex items-center gap-2.5 border-b border-slate-200/80 px-3.5 py-3.5">
          <img
            src={veLogo}
            alt="Virtual Employee"
            className="sidebar-brand-icon h-9 w-9 shrink-0 rounded-xl object-contain"
          />
          <div className="sidebar-brand min-w-0 flex-1 overflow-hidden">
            <div className="truncate text-[13.5px] font-bold leading-snug tracking-tight text-slate-900 dark:text-slate-100">
              VE Lead Intelligence
            </div>
            <div className="mt-1 flex items-center">
              <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-teal-500/30 bg-teal-500/10 px-1.5 py-px text-[9px] font-bold uppercase tracking-wider text-teal-700 dark:border-[#00C4A7]/35 dark:bg-[#00C4A7]/15 dark:text-[#00E5B8]">
                <span aria-hidden="true" className="h-1 w-1 rounded-full bg-teal-500 dark:bg-[#00E5B8]" />
                v1.0.0 · Beta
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
                  onMouseEnter={() => prefetchRoute(item.to)}
                  onFocus={() => prefetchRoute(item.to)}
                  onClick={() => setMenuOpen(false)}
                  end={item.to === "/"}
                  className={({ isActive }) =>
                    `flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-xl px-3 py-2 text-[13.5px] font-medium transition ${isActive ? "bg-indigo-50 text-indigo-700 font-semibold" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                    }`
                  }
                >
                  <item.icon className="h-4 w-4 shrink-0" />
                  <span className="sidebar-label">{item.label}</span>
                </NavLink>
              ))}
              {me?.role === "admin" && (
                <>
                  <p className="sidebar-section mt-3 px-3 pb-1.5 text-[10px] font-bold uppercase tracking-[0.16em] text-slate-500">
                    Administration
                  </p>
                  <NavLink
                    to="/admin/users"
                    aria-label="User Management"
                    title={sidebarCollapsed ? "User Management" : undefined}
                    onClick={() => setMenuOpen(false)}
                    className={({ isActive }) =>
                      `flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-xl px-3 py-2 text-[13.5px] font-medium transition ${isActive ? "bg-indigo-50 text-indigo-700 font-semibold" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                      }`
                    }
                  >
                    <UserCog className="h-4 w-4 shrink-0" />
                    <span className="sidebar-label">User Management</span>
                  </NavLink>
                </>
              )}
            </nav>

            <div className="sidebar-footer border-t border-slate-200/80 p-3 dark:border-white/[0.07]">
              <div className="flex items-center justify-between gap-2 rounded-2xl border border-slate-200/80 bg-slate-50/80 p-1.5 shadow-sm transition-colors dark:border-white/[0.08] dark:bg-white/[0.03] lg:block">
                <NavLink
                  to="/profile"
                  aria-label="Profile"
                  title={sidebarCollapsed ? (me ? `${me.full_name} (${me.role})` : "Profile") : "View profile"}
                  onClick={() => setMenuOpen(false)}
                  className={({ isActive }) =>
                    `sidebar-user group flex min-w-0 items-center gap-2.5 rounded-xl px-2 py-1.5 transition-all ${
                      isActive
                        ? "bg-teal-500/10 text-teal-900 ring-1 ring-teal-500/30 dark:bg-[#00C4A7]/10 dark:text-white dark:ring-[#00C4A7]/30"
                        : "text-slate-700 hover:bg-white/90 dark:text-slate-200 dark:hover:bg-white/[0.05]"
                    }`
                  }
                >
                  <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-[#00C4A7] to-indigo-600 text-[11px] font-bold tracking-tight text-white shadow-sm ring-1 ring-white/20">
                    {me?.full_name
                      ? me.full_name
                          .trim()
                          .split(/\s+/)
                          .slice(0, 2)
                          .map((part) => part[0]?.toUpperCase() ?? "")
                          .join("")
                      : "VE"}
                    <span
                      aria-hidden="true"
                      className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-emerald-400 dark:border-[#12141b]"
                    />
                  </div>
                  <div className="sidebar-label min-w-0 flex-1">
                    <div className="truncate text-xs font-semibold leading-tight text-slate-900 dark:text-slate-100">
                      {me ? me.full_name : "Loading..."}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1.5">
                      <span className="inline-block rounded bg-teal-500/10 px-1.5 py-px text-[9px] font-semibold uppercase tracking-wider text-teal-700 dark:bg-[#00C4A7]/15 dark:text-[#00E5B8]">
                        {me ? me.role : "USER"}
                      </span>
                      <span className="truncate text-[10px] text-slate-400 transition-colors group-hover:text-slate-600 dark:text-slate-500 dark:group-hover:text-slate-300">
                        Account
                      </span>
                    </div>
                  </div>
                </NavLink>

                <div className="sidebar-actions flex items-center gap-1 lg:mt-1.5 lg:border-t lg:border-slate-200/70 lg:pt-1.5 lg:dark:border-white/[0.06]">
                  <button
                    type="button"
                    aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
                    title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
                    onClick={toggleTheme}
                    className="theme-toggle-btn flex items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-[11px] font-medium text-slate-600 transition-all hover:bg-white hover:text-slate-900 dark:text-slate-400 dark:hover:bg-white/[0.07] dark:hover:text-slate-100 lg:flex-1"
                  >
                    {theme === "dark" ? (
                      <>
                        <Sun className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                        <span className="sidebar-label">Light</span>
                      </>
                    ) : (
                      <>
                        <Moon className="h-3.5 w-3.5 shrink-0 text-indigo-600" />
                        <span className="sidebar-label">Dark</span>
                      </>
                    )}
                  </button>
                  <span aria-hidden="true" className="hidden h-3.5 w-px bg-slate-200/80 dark:bg-white/[0.08] lg:block" />
                  <button
                    type="button"
                    aria-label="Logout"
                    title="Logout"
                    onClick={handleLogout}
                    className="flex items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-[11px] font-medium text-slate-600 transition-all hover:bg-rose-500/10 hover:text-rose-600 dark:text-slate-400 dark:hover:bg-rose-500/15 dark:hover:text-rose-400 lg:flex-1"
                  >
                    <LogOut className="h-3.5 w-3.5 shrink-0" />
                    <span className="sidebar-label">Logout</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </aside>

      <main id="main-content" tabIndex={-1} className="app-main relative min-h-64 min-w-0 flex-1 p-4 sm:p-6 lg:p-8">
        {theme === "dark" && (
          <div aria-hidden="true" className="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
            <div className="absolute -top-32 left-1/4 h-96 w-96 rounded-full bg-[#00E5B8]/[0.06] blur-3xl" />
            <div className="absolute right-1/6 bottom-0 h-96 w-96 rounded-full bg-white/[0.03] blur-3xl" />
            <StippleGradient className="opacity-20" />
          </div>
        )}
        <Suspense fallback={null}>
          <Outlet />
        </Suspense>
      </main>
      {confirmLogout && (
        <Dialog titleId="logout-confirm-dialog-title" onClose={() => setConfirmLogout(false)}>
          <div className="space-y-4">
            <h2 id="logout-confirm-dialog-title" className="text-base font-semibold text-slate-900">
              Confirm Sign Out
            </h2>
            <p className="text-sm text-slate-600">
              Are you sure you want to sign out of your workspace session?
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmLogout(false)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setConfirmLogout(false);
                  logout();
                }}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700"
              >
                Confirm Logout
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
};

export const Layout: React.FC = () => {
  const existingAuth = useOptionalAuth();
  if (existingAuth) {
    return <LayoutContent />;
  }
  return (
    <AuthProvider>
      <LayoutContent />
    </AuthProvider>
  );
};
