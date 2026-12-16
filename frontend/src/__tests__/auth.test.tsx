import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import App from "../App";
import { api, ApiError, clearAuthState, getCsrfToken, setAuthToken } from "../lib/api";

function renderApp(initialRoute = "/") {
  const qc = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialRoute]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Frontend OAuth2/Session Auth Integration", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    clearAuthState();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("redirects unauthenticated users from protected routes to /login and navigates to dashboard on login", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me") || url.endsWith("/auth/refresh")) {
        return new Response(
          JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Unauthorized" } }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/auth/login")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: {
              expires_at: "2026-12-31T00:00:00Z",
              csrf_token: "csrf-login-ok",
              user: { id: "admin-1", email: "admin@virtualemployee.local", full_name: "VE System Admin", role: "admin", is_active: true },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/health/ready")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: {
              ready: true,
              research_ready: true,
              database: true,
              redis: true,
              redis_detail: "ok",
              broker: { ok: true, detail: "ok" },
              result_backend: { ok: true, detail: "ok" },
              worker: { ok: true, workers: ["w1"], active_tasks: 0, reserved_tasks: 0, detail: "ready" },
              outbox: { pending: 0, failed: 0 },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/research/dashboard/stats")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: {
              total_leads: 1,
              total_companies: 1,
              research_completed: 1,
              research_running: 0,
              research_failures: 0,
              triage_distribution: { LOW: 1, MEDIUM: 0, HIGH: 0 },
              opportunity_overview: { average_opportunity_score: 80, high_opportunity_count: 1 },
              recent_research: [],
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ success: true, data: [] }), { status: 200 });
    });

    renderApp("/leads");

    expect(await screen.findByText(/AI-Powered Lead Research & Verification/i)).toBeInTheDocument();
    expect(screen.queryByText("admin123")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Email or Username"), { target: { value: "ops_admin" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "StrongSecret#2026" } });
    fireEvent.click(screen.getByRole("button", { name: /^Sign in$/i }));

    // The branded loader covers the app after sign-in, then clears to reveal the dashboard.
    expect(await screen.findByText("Loading your dashboard…")).toBeInTheDocument();
    expect(await screen.findByText(/Lead Research Dashboard/i)).toBeInTheDocument();
    expect(screen.getByTestId("brand-loader")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId("brand-loader")).not.toBeInTheDocument(), { timeout: 3000 });
    expect(getCsrfToken()).toBe("csrf-login-ok");
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    // Navigating between pages does NOT re-call /auth/me unnecessarily
    const meCallsBefore = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/auth/me")).length;
    fireEvent.click(screen.getByRole("link", { name: "Leads & Research" }));
    expect(await screen.findByRole("heading", { name: "Leads & Research", level: 1 })).toBeInTheDocument();
    expect(screen.queryByTestId("brand-loader")).not.toBeInTheDocument();
    const meCallsAfter = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/auth/me")).length;
    expect(meCallsAfter).toBe(meCallsBefore);
  });

  it("deduplicates concurrent 401 refresh calls and retries eligible requests", async () => {
    setAuthToken("");
    let accessExpired = true;
    let refreshCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        accessExpired = false;
        return new Response(
          JSON.stringify({
            success: true,
            data: {
              expires_at: "2026-12-31T00:00:00Z",
              csrf_token: "csrf-rotated-1",
              user: { id: "admin-1", email: "admin@virtualemployee.local", full_name: "VE System Admin", role: "admin", is_active: true },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (accessExpired) {
        return new Response(
          JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Access token has expired" } }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ success: true, data: { ok: true } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const [r1, r2, r3] = await Promise.all([
      api.getDashboardStats(),
      api.listLeads(),
      api.getHealthReady(),
    ]);
    expect(r1).toEqual({ ok: true });
    expect(r2).toEqual({ ok: true });
    expect(r3).toEqual({ ok: true });
    expect(refreshCalls).toBe(1);
    expect(getCsrfToken()).toBe("csrf-rotated-1");
  });

  it("redirects to login with session-expired notice when refresh fails mid-session without looping", async () => {
    let refreshAttempts = 0;
    let loggedIn = true;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me") && loggedIn) {
        return new Response(
          JSON.stringify({
            success: true,
            data: { id: "admin-1", email: "admin@virtualemployee.local", full_name: "VE System Admin", role: "admin", is_active: true, csrf_token: "csrf-1" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/auth/refresh")) {
        refreshAttempts += 1;
        return new Response(
          JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Refresh expired" } }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/health/ready")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: {
              ready: true,
              research_ready: true,
              database: true,
              redis: true,
              redis_detail: "ok",
              broker: { ok: true, detail: "ok" },
              result_backend: { ok: true, detail: "ok" },
              worker: { ok: true, workers: ["w1"], active_tasks: 0, reserved_tasks: 0, detail: "ready" },
              outbox: { pending: 0, failed: 0 },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/research/dashboard/stats")) {
        loggedIn = false;
        return new Response(
          JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Session expired" } }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Unauthorized" } }), { status: 401 });
    });

    renderApp("/");

    expect(await screen.findByText(/Your session has expired\. Please sign in again\./i)).toBeInTheDocument();
    await waitFor(() => expect(refreshAttempts).toBe(1));
  });

  it("flips smoothly between Sign In and Create Account views", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Unauthorized" } }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      })
    );

    renderApp("/login");

    expect(await screen.findByLabelText("Email or Username")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Create Account" }));

    expect(await screen.findByRole("heading", { name: "Create Account" })).toBeInTheDocument();
    expect(screen.getByLabelText("Full Name")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Sign In" }));

    expect(await screen.findByLabelText("Email or Username")).toBeInTheDocument();
  });

  it("falls back to Sign In with email pre-filled when automatic sign-in is refused", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/register")) {
        return new Response(
          JSON.stringify({
            success: true,
            data: {
              user: {
                id: "u-new",
                email: "newuser@company.com",
                full_name: "New User",
                role: "user",
                is_active: true,
                email_verified: false,
              },
              verification_email_sent: false,
              configuration_required: null,
              message: "Account created successfully. You can sign in now.",
            },
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ success: false, data: null, error: { code: "HTTP_401", message: "Unauthorized" } }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      });
    });

    renderApp("/register");

    fireEvent.change(await screen.findByLabelText("Full Name"), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText("Email Address"), { target: { value: "newuser@company.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret123" } });
    fireEvent.change(screen.getByLabelText("Confirm Password"), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /Create Account/i }));

    const continueLink = await screen.findByRole("link", { name: /Continue to Sign In/i });
    fireEvent.click(continueLink);

    const identifierInput = await screen.findByLabelText("Email or Username");
    expect(identifierInput).toHaveValue("newuser@company.com");
  });

  it("signs new users in and takes them to the dashboard after creating an account", async () => {
    const user = { id: "u-new", email: "newuser@company.com", full_name: "New User", role: "user", is_active: true };
    vi.spyOn(api, "getMe").mockRejectedValue(new ApiError(401, "HTTP_401", "Unauthorized"));
    vi.spyOn(api, "register").mockResolvedValue({
      user,
      email_delivery_configured: false,
      verification_email_sent: false,
      configuration_required: null,
      message: "Account created successfully. You can sign in now.",
    });
    const loginSpy = vi
      .spyOn(api, "login")
      .mockResolvedValue({ expires_at: "2026-12-31T00:00:00Z", csrf_token: "csrf-new", user });
    vi.spyOn(api, "getDashboardStats").mockResolvedValue({
      total_leads: 0,
      total_companies: 0,
      research_completed: 0,
      research_running: 0,
      research_failures: 0,
      triage_distribution: { LOW: 0, MEDIUM: 0, HIGH: 0 },
      opportunity_overview: { average_opportunity_score: 0, high_opportunity_count: 0 },
      recent_research: [],
    });
    vi.spyOn(api, "getHealthReady").mockImplementation(() => new Promise(() => {}));
    vi.spyOn(api, "listLeads").mockResolvedValue([]);

    renderApp("/register");

    fireEvent.change(await screen.findByLabelText("Full Name"), { target: { value: "New User" } });
    fireEvent.change(screen.getByLabelText("Email Address"), { target: { value: "newuser@company.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret123" } });
    fireEvent.change(screen.getByLabelText("Confirm Password"), { target: { value: "secret123" } });
    fireEvent.click(screen.getByRole("button", { name: /Create Account/i }));

    expect(await screen.findByText("Loading your dashboard…")).toBeInTheDocument();
    expect(await screen.findByText(/Lead Research Dashboard/i)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Continue to Sign In/i })).not.toBeInTheDocument();
    expect(loginSpy).toHaveBeenCalledTimes(1);
  });
});
