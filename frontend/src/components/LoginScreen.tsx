import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, Eye, EyeOff, KeyRound, ShieldCheck, Sparkles } from "lucide-react";
import { api, ApiError } from "../lib/api";

interface LoginScreenProps {
  sessionNotice?: string | null;
  onAuthenticated: (token: string, verified?: boolean) => void;
}

export const LoginScreen: React.FC<LoginScreenProps> = ({ sessionNotice, onAuthenticated }) => {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [showPatFallback, setShowPatFallback] = useState(false);
  const [patInput, setPatInput] = useState("");

  const {
    data: authConfig,
    isLoading: isLoadingAuthConfig,
    isError: isAuthConfigError,
    error: authConfigError,
  } = useQuery({
    queryKey: ["auth-config"],
    queryFn: api.getAuthConfig,
    retry: 3,
    retryDelay: 1500,
  });

  const demoDisabled = authConfig?.demo_mode === false;
  const demoUsername = authConfig?.demo_username;
  const configuredDemoPass = import.meta.env.VITE_DEMO_PASSWORD?.trim();
  const demoPassword =
    configuredDemoPass && (!import.meta.env.VITE_DEMO_USERNAME || demoUsername === import.meta.env.VITE_DEMO_USERNAME)
      ? configuredDemoPass
      : demoUsername === "admin"
      ? "admin123"
      : undefined;

  const handleUseDemoCredentials = () => {
    setUsername(demoUsername || "");
    if (demoPassword) {
      setPassword(demoPassword);
    }
    setErrorMsg(null);
  };

  const signIn = async (loginUsername: string, loginPassword: string) => {
    const trimmedUser = loginUsername.trim();
    if (!trimmedUser || !loginPassword) {
      setErrorMsg("Please enter both username and password.");
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const res = await api.login(trimmedUser, loginPassword);
      onAuthenticated(res.token, true);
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

  const handleLoginSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void signIn(username, password);
  };

  const handlePatSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = patInput.trim();
    if (!cleaned) {
      setErrorMsg("Please enter a Personal Access Token.");
      return;
    }
    setErrorMsg(null);
    onAuthenticated(cleaned);
  };

  return (
    <main className="login-background flex min-h-screen items-center justify-center px-4 py-8 sm:py-12">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-xl shadow-indigo-950/5 sm:p-8">
        <div className="flex flex-col items-center text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
            <ShieldCheck className="h-6 w-6" />
          </div>
          <div className="flex items-center justify-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-indigo-600">Virtual Employee</span>
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                (authConfig?.app_env ?? (import.meta.env.DEV ? "development" : "production")) === "production"
                  ? "bg-emerald-100 text-emerald-700"
                  : "bg-amber-100 text-amber-800"
              }`}
            >
              {(authConfig?.app_env ?? (import.meta.env.DEV ? "development" : "production")) === "production" ? "PROD" : "DEV"}
            </span>
          </div>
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

        {isLoadingAuthConfig && (
          <p className="text-center text-xs text-slate-500">Connecting to authentication service...</p>
        )}

        {isAuthConfigError && (
          <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800">
            The sign-in service is unavailable. Please try again shortly. {(authConfigError as Error)?.message}
          </div>
        )}

        <form onSubmit={handleLoginSubmit} noValidate className="space-y-4">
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
            <button
              type="button"
              disabled={submitting}
              onClick={() => {
                setUsername(demoUsername || "admin");
                setPassword(demoPassword || "admin123");
                setErrorMsg("");
              }}
              className="rounded-lg border border-slate-300 bg-slate-50 px-3.5 py-2.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 disabled:opacity-50"
            >
              Autofill Admin Credentials
            </button>
          </div>
        </form>

        {authConfig?.demo_mode && demoUsername && (
          <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-4">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-indigo-900">
              <Sparkles className="h-3.5 w-3.5 text-indigo-600" />
              Demo sign-in
            </div>
            <div className="space-y-0.5 text-xs text-indigo-900">
              <div>
                <span className="font-medium">Username:</span> <code className="rounded bg-white px-1.5 py-0.5">{demoUsername}</code>
              </div>
              {demoPassword && (
                <div>
                  <span className="font-medium">Password:</span> <code className="rounded bg-white px-1.5 py-0.5">{demoPassword}</code>
                </div>
              )}
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => {
                  if (demoPassword) {
                    setUsername(demoUsername);
                    setPassword(demoPassword);
                    void signIn(demoUsername, demoPassword);
                  } else {
                    handleUseDemoCredentials();
                  }
                }}
                className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-50"
              >
                {demoPassword ? `Log in as ${demoUsername}` : "Fill demo username"}
              </button>
            </div>
          </div>
        )}

        <div className="border-t border-slate-100 pt-3">
          <button
            type="button"
            onClick={() => setShowPatFallback((v) => !v)}
            className={demoDisabled ? "hidden" : "flex w-full items-center justify-center gap-1.5 text-xs font-medium text-slate-500 hover:text-slate-800"}
          >
            <KeyRound className="h-3.5 w-3.5" />
            {showPatFallback ? "Hide Personal Access Token sign-in" : "Sign in with Personal Access Token (PAT)"}
          </button>

          {(showPatFallback || demoDisabled) && (
            <form onSubmit={handlePatSubmit} className="mt-3 space-y-2">
              <label htmlFor="login-pat" className="block text-xs font-medium text-slate-700">Personal Access Token</label>
              <input
                id="login-pat"
                type="password"
                value={patInput}
                onChange={(e) => setPatInput(e.target.value)}
                placeholder="ve_pat_..."
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="submit"
                className="w-full rounded-lg border border-slate-300 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Connect with PAT
              </button>
            </form>
          )}
        </div>
      </div>
    </main>
  );
};
