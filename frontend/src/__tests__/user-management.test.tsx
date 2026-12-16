import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import App from "../App";
import { api, clearAuthState } from "../lib/api";

function renderApp(initialRoute: string) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialRoute]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Registration, Recovery, Profile, and Admin User Management", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    clearAuthState();
  });

  it("validates and submits public user registration with password strength meter and honest email status", async () => {
    vi.spyOn(api, "getMe").mockRejectedValue(new Error("Unauthorized"));
    const registerSpy = vi.spyOn(api, "register").mockResolvedValue({
      user: {
        id: "u-new",
        email: "jane@company.com",
        full_name: "Jane Doe",
        role: "user",
        is_active: true,
        is_email_verified: false,
      },
      email_delivery_configured: false,
      verification_email_sent: false,
      configuration_required: "Email delivery is not configured on the server.",
      message: "Account created, but verification email was not sent because SMTP email delivery is not configured.",
    });

    renderApp("/register");
    expect(await screen.findByRole("heading", { name: /Create Account/i })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Full Name"), { target: { value: "Jane Doe" } });
    fireEvent.change(screen.getByLabelText("Email Address"), { target: { value: "jane@company.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pass12" } });
    expect(screen.getByText("Fair")).toBeInTheDocument();
    expect(screen.queryByText(/At least 10 characters/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Confirm Password"), { target: { value: "mismatch" } });
    expect(screen.getByText(/Passwords do not match/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Confirm Password"), { target: { value: "pass12" } });
    fireEvent.click(screen.getByRole("button", { name: /Create Account/i }));

    await waitFor(() =>
      expect(registerSpy).toHaveBeenCalledWith({
        full_name: "Jane Doe",
        email: "jane@company.com",
        password: "pass12",
        confirm_password: "pass12",
      })
    );
    expect(await screen.findByText(/Account created for jane@company\.com/i)).toBeInTheDocument();
    expect(screen.queryByText(/SMTP/i)).not.toBeInTheDocument();
  });

  it("supports forgot-password and reset-password flows", async () => {
    vi.spyOn(api, "getMe").mockRejectedValue(new Error("Unauthorized"));
    const forgotSpy = vi.spyOn(api, "forgotPassword").mockResolvedValue({
      email_delivery_configured: true,
      sent: true,
      message: "If an account exists for that email address, a password reset link has been sent.",
    });
    const resetSpy = vi.spyOn(api, "resetPassword").mockResolvedValue({
      reset: true,
      revoked_sessions: 1,
    });

    const { unmount } = renderApp("/forgot-password");
    fireEvent.change(await screen.findByLabelText("Registered Email Address"), { target: { value: "jane@company.com" } });
    fireEvent.click(screen.getByRole("button", { name: /Send Reset Link/i }));
    await waitFor(() => expect(forgotSpy).toHaveBeenCalledWith("jane@company.com"));
    expect(await screen.findByText(/password reset link has been sent/i)).toBeInTheDocument();
    unmount();

    renderApp("/reset-password?token=ve_pr_validtoken123456");
    fireEvent.change(await screen.findByLabelText("New Password"), { target: { value: "NewStrongPass#2026!" } });
    fireEvent.change(screen.getByLabelText("Confirm New Password"), { target: { value: "NewStrongPass#2026!" } });
    fireEvent.click(screen.getByRole("button", { name: /Reset Password/i }));
    await waitFor(() =>
      expect(resetSpy).toHaveBeenCalledWith({
        token: "ve_pr_validtoken123456",
        new_password: "NewStrongPass#2026!",
        confirm_password: "NewStrongPass#2026!",
      })
    );
    expect(await screen.findByText(/Your password has been updated/i)).toBeInTheDocument();
  });

  it("renders Profile page for regular users and blocks regular users from Admin User Management", async () => {
    vi.spyOn(api, "getMe").mockResolvedValue({
      id: "u-1",
      email: "jane@company.com",
      full_name: "Jane Doe",
      role: "user",
      is_active: true,
      is_email_verified: true,
      created_at: "2026-12-16T00:00:00Z",
    });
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

    const { unmount } = renderApp("/profile");
    expect(await screen.findByRole("heading", { name: /Account Profile/i })).toBeInTheDocument();
    expect(screen.getByText("jane@company.com")).toBeInTheDocument();
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "User Management" })).not.toBeInTheDocument();
    unmount();

    // Visiting /admin/users as non-admin redirects to Dashboard
    renderApp("/admin/users");
    expect(await screen.findByRole("heading", { name: /Lead Research Dashboard/i })).toBeInTheDocument();
  });

  it("renders Admin User Management with protected admin guard and user actions", async () => {
    vi.spyOn(api, "getMe").mockResolvedValue({
      id: "adm-1",
      username: "ops_admin",
      email: "admin@virtualemployee.local",
      full_name: "VE System Admin",
      role: "admin",
      is_active: true,
      is_email_verified: true,
    });
    vi.spyOn(api, "listUsers").mockResolvedValue([
      {
        id: "adm-1",
        username: "ops_admin",
        email: "admin@virtualemployee.local",
        pending_email: null,
        full_name: "VE System Admin",
        role: "admin",
        is_active: true,
        is_email_verified: true,
        email_verified_at: "2026-12-01T00:00:00Z",
        created_at: "2026-12-01T00:00:00Z",
        last_login_at: "2026-12-16T10:00:00Z",
        total_leads: 10,
        total_research_jobs: 10,
        active_sessions: 1,
        is_protected_admin: true,
      },
      {
        id: "u-2",
        username: null,
        email: "jane@company.com",
        pending_email: null,
        full_name: "Jane Doe",
        role: "user",
        is_active: true,
        is_email_verified: false,
        email_verified_at: null,
        created_at: "2026-12-16T08:00:00Z",
        last_login_at: null,
        total_leads: 3,
        total_research_jobs: 3,
        active_sessions: 1,
        is_protected_admin: false,
      },
    ]);
    const deactSpy = vi.spyOn(api, "deactivateUser").mockResolvedValue({
      id: "u-2",
      is_active: false,
      revoked_sessions: 1,
    });

    renderApp("/admin/users");
    expect(await screen.findByText("Jane Doe")).toBeInTheDocument();
    expect(screen.getByText("Protected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Deactivate/i }));
    await waitFor(() => expect(deactSpy).toHaveBeenCalledWith("u-2"));
  });
});
