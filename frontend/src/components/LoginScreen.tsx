import React, { useState } from "react";
import { AlertCircle, Eye, EyeOff, ShieldCheck } from "lucide-react";
import { api, ApiError, type LoginResponse } from "../lib/api";

interface LoginScreenProps {
  sessionNotice?: string | null;
  onAuthenticated: (result: { login: LoginResponse }) => void;
}

export const LoginScreen: React.FC<LoginScreenProps> = ({ sessionNotice, onAuthenticated }) => {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedUser = username.trim();
    if (!trimmedUser || !password) {
      setErrorMsg("Please enter both username and password.");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await api.login(trimmedUser, password);
      onAuthenticated({ login: res });
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message || "Authentication failed.");
      } else {
        setErrorMsg("Unable to reach authentication service.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="login-background flex min-h-screen items-center justify-center px-4 py-8 sm:py-12">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-xl shadow-indigo-950/5 sm:p-8">
        <div className="flex flex-col items-center text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
            <ShieldCheck className="h-6 w-6" />
          </div>
          <span className="text-xs font-semibold uppercase tracking-wider text-indigo-600">Virtual Employee</span>
          <h1 className="mt-1 text-xl font-bold text-slate-900">AI-Powered Lead Research &amp; Verification</h1>
          <p className="mt-1 text-xs text-slate-500">Sign in to access lead verification, risk triage, and intelligence reports.</p>
        </div>

        {(sessionNotice || errorMsg) && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{errorMsg || sessionNotice}</span>
          </div>
        )}

        <form onSubmit={(e) => void handleLoginSubmit(e)} noValidate className="space-y-4">
          <div>
            <label htmlFor="login-username" className="mb-1 block text-xs font-semibold text-slate-700">
              Username or Email
            </label>
            <input
              id="login-username"
              name="username"
              type="text"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="Enter username"
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </div>

          <div>
            <label htmlFor="login-password" className="mb-1 block text-xs font-semibold text-slate-700">
              Password
            </label>
            <div className="relative">
              <input
                id="login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 pr-10 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? "Hide password" : "Show password"}
                className="absolute right-2.5 top-2 text-slate-400 hover:text-slate-600"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          <div className="flex flex-col gap-2 sm:flex-row">
            <button
              type="submit"
              disabled={submitting}
              className="flex-1 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-50"
            >
              {submitting ? "Signing in..." : "Login"}
            </button>
          </div>
        </form>

        <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-4 text-xs text-indigo-950">
          <div className="space-y-1">
            <div>
              <span className="font-semibold">Username:</span>{" "}
              <code className="rounded bg-white px-1.5 py-0.5">admin</code>
            </div>
            <div>
              <span className="font-semibold">Password:</span>{" "}
              <code className="rounded bg-white px-1.5 py-0.5">admin123</code>
            </div>
          </div>
        </div>
      </div>
    </main>
  );
};
