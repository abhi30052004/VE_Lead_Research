import React, { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Eye, EyeOff, Loader2, Lock, ShieldCheck, UserPlus } from "lucide-react";
import { api, ApiError, type LoginResponse, type RegisterResponse } from "../lib/api";
import { useOptionalAuth } from "../contexts/AuthContext";
import { PasswordStrengthMeter } from "./PasswordStrengthMeter";

export type AuthFlipMode = "login" | "register";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const FLIP_DURATION_MS = 550;
const AUTH_INPUT_CLASS =
  "w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900 focus:border-indigo-400 focus:outline-none focus:ring-1 focus:ring-indigo-500/20 disabled:bg-slate-50 disabled:text-slate-500";

interface AuthFlipCardProps {
  initialMode: AuthFlipMode;
  sessionNotice?: string | null;
  onAuthenticated?: (result: { login: LoginResponse }) => void;
}

export const AuthFlipCard: React.FC<AuthFlipCardProps> = ({ initialMode, sessionNotice, onAuthenticated }) => {
  const auth = useOptionalAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const [mode, setMode] = useState<AuthFlipMode>(initialMode);
  const [isAnimating, setIsAnimating] = useState(false);
  const flipTimerRef = useRef<number | null>(null);

  // Login state
  const [identifier, setIdentifier] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [rememberMe, setRememberMe] = useState(false);
  const [showLoginPassword, setShowLoginPassword] = useState(false);
  const [loginSubmitting, setLoginSubmitting] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  // Register state
  const [fullName, setFullName] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regPassword, setRegPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showRegPassword, setShowRegPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [regSubmitting, setRegSubmitting] = useState(false);
  const [regError, setRegError] = useState<string | null>(null);
  const [regResult, setRegResult] = useState<RegisterResponse | null>(null);

  useEffect(() => {
    setMode(initialMode);
  }, [initialMode]);

  useEffect(() => {
    return () => {
      if (flipTimerRef.current !== null) {
        window.clearTimeout(flipTimerRef.current);
      }
    };
  }, []);

  const flipTo = (nextMode: AuthFlipMode) => {
    if (nextMode === mode) {
      return;
    }
    if (flipTimerRef.current !== null) {
      window.clearTimeout(flipTimerRef.current);
    }
    setLoginError(null);
    setRegError(null);
    if (nextMode === "register") {
      setRegResult(null);
    }
    setIsAnimating(true);
    setMode(nextMode);

    if (location.pathname === "/login" || location.pathname === "/register") {
      navigate(nextMode === "register" ? "/register" : "/login", { replace: true });
    }

    flipTimerRef.current = window.setTimeout(() => {
      setIsAnimating(false);
      flipTimerRef.current = null;
    }, FLIP_DURATION_MS);
  };

  const handleFlipLinkClick = (e: React.MouseEvent<HTMLAnchorElement>, nextMode: AuthFlipMode) => {
    e.preventDefault();
    flipTo(nextMode);
  };

  const signIn = (username: string, password: string, remember: boolean): Promise<LoginResponse> => {
    if (auth) return auth.login(username, password, remember);
    return remember ? api.login(username, password, true) : api.login(username, password);
  };

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedUser = identifier.trim();
    if (!trimmedUser || !loginPassword) {
      setLoginError("Please enter both email/username and password.");
      return;
    }

    setLoginSubmitting(true);
    setLoginError(null);
    try {
      const res = await signIn(trimmedUser, loginPassword, rememberMe);
      onAuthenticated?.({ login: res });
    } catch (err) {
      if (err instanceof ApiError) {
        setLoginError(err.message || "Authentication failed.");
      } else {
        setLoginError("Unable to reach authentication service.");
      }
    } finally {
      setLoginSubmitting(false);
    }
  };

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedName = fullName.trim();
    const cleanedEmail = regEmail.trim().toLowerCase();

    if (cleanedName.length < 2) {
      setRegError("Please enter your full name (at least 2 characters).");
      return;
    }
    if (!EMAIL_PATTERN.test(cleanedEmail)) {
      setRegError("Please enter a valid email address.");
      return;
    }
    if (!regPassword) {
      setRegError("Please enter a password.");
      return;
    }
    if (regPassword !== confirmPassword) {
      setRegError("Passwords do not match.");
      return;
    }

    setRegSubmitting(true);
    setRegError(null);
    try {
      const res = await api.register({
        full_name: cleanedName,
        email: cleanedEmail,
        password: regPassword,
        confirm_password: confirmPassword,
      });
      setIdentifier(res.user.email);
      const login = await signIn(res.user.email, regPassword, false).catch(() => null);
      if (login) {
        onAuthenticated?.({ login });
        return;
      }
      // Sign-in was refused, e.g. because the email must be verified first.
      setRegResult(res);
      setRegPassword("");
      setConfirmPassword("");
    } catch (err) {
      if (err instanceof ApiError) {
        setRegError(err.message || "Could not create account.");
      } else {
        setRegError("Unable to reach registration service.");
      }
    } finally {
      setRegSubmitting(false);
    }
  };

  const effectiveNotice = loginError || sessionNotice || auth?.sessionNotice || null;
  const isRegister = mode === "register";
  const renderFront = !isRegister || isAnimating;
  const renderBack = isRegister || isAnimating;

  return (
    <main className="login-background flex min-h-screen flex-col items-center justify-center px-4 py-8 sm:py-12">
      <div className="w-full max-w-md">
        <div className="auth-flip-scene">
          <div className="auth-flip-card" data-flipped={isRegister ? "true" : "false"}>
            {/* Front Face: Sign In */}
            <section
              aria-hidden={isRegister}
              className={`auth-flip-face rounded-2xl border border-slate-200 bg-white p-6 shadow-xl shadow-indigo-950/5 sm:p-8 ${
                isRegister ? "pointer-events-none" : ""
              }`}
            >
              {renderFront && (
                <div className="space-y-6">
                  <div className="flex flex-col items-center text-center">
                    <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
                      <ShieldCheck className="h-6 w-6" />
                    </div>
                    <span className="text-xs font-semibold uppercase tracking-wider text-indigo-600">Virtual Employee</span>
                    <h1 className="mt-1 text-xl font-bold text-slate-900">AI-Powered Lead Research &amp; Verification</h1>
                    <p className="mt-1 text-xs text-slate-500">
                      Sign in with your account to submit leads, monitor research, and review intelligence reports.
                    </p>
                  </div>

                  {effectiveNotice && (
                    <div
                      role="alert"
                      className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700"
                    >
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>{effectiveNotice}</span>
                    </div>
                  )}

                  <form onSubmit={(e) => void handleLoginSubmit(e)} noValidate className="space-y-4">
                    <div>
                      <label htmlFor="login-username" className="mb-1 block text-xs font-semibold text-slate-700">
                        Email or Username
                      </label>
                      <input
                        id="login-username"
                        name="username"
                        type="text"
                        autoComplete="username"
                        disabled={loginSubmitting || isRegister}
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value)}
                        placeholder="name@company.com or admin username"
                        className={AUTH_INPUT_CLASS}
                      />
                    </div>

                    <div>
                      <div className="mb-1 flex items-center justify-between">
                        <label htmlFor="login-password" className="block text-xs font-semibold text-slate-700">
                          Password
                        </label>
                        <Link to="/forgot-password" className="text-xs font-medium text-indigo-600 hover:text-indigo-700 hover:underline">
                          Forgot password?
                        </Link>
                      </div>
                      <div className="relative">
                        <input
                          id="login-password"
                          name="password"
                          type={showLoginPassword ? "text" : "password"}
                          autoComplete="current-password"
                          disabled={loginSubmitting || isRegister}
                          value={loginPassword}
                          onChange={(e) => setLoginPassword(e.target.value)}
                          placeholder="Enter password"
                          className={`${AUTH_INPUT_CLASS} pr-10`}
                        />
                        <button
                          type="button"
                          onClick={() => setShowLoginPassword((prev) => !prev)}
                          aria-label={showLoginPassword ? "Hide password" : "Show password"}
                          className="absolute right-2.5 top-2 text-slate-400 hover:text-slate-600"
                        >
                          {showLoginPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                        </button>
                      </div>
                    </div>

                    <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-600">
                      <input
                        type="checkbox"
                        checked={rememberMe}
                        disabled={loginSubmitting || isRegister}
                        onChange={(e) => setRememberMe(e.target.checked)}
                        className="h-4 w-4 rounded border-slate-200 text-indigo-600 focus:ring-indigo-500"
                      />
                      <span>Remember me on this device</span>
                    </label>

                    <button
                      type="submit"
                      disabled={loginSubmitting || isRegister}
                      aria-busy={loginSubmitting}
                      className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      {loginSubmitting ? (
                        <>
                          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                          <span>Signing in...</span>
                        </>
                      ) : (
                        <>
                          <Lock className="h-4 w-4" aria-hidden="true" />
                          <span>Sign in</span>
                        </>
                      )}
                    </button>
                  </form>

                  <div className="border-t border-slate-200 pt-4 text-center text-xs text-slate-600">
                    Don&apos;t have an account?{" "}
                    <Link
                      to="/register"
                      onClick={(e) => handleFlipLinkClick(e, "register")}
                      className="font-semibold text-indigo-600 hover:text-indigo-700 hover:underline"
                    >
                      Create Account
                    </Link>
                  </div>
                </div>
              )}
            </section>

            {/* Back Face: Create Account */}
            <section
              aria-hidden={!isRegister}
              className={`auth-flip-face auth-flip-face--back rounded-2xl border border-slate-200 bg-white p-6 shadow-xl shadow-indigo-950/5 sm:p-8 ${
                !isRegister ? "pointer-events-none" : ""
              }`}
            >
              {renderBack && (
                <div className="space-y-6">
                  <div className="flex flex-col items-center text-center">
                    <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
                      <ShieldCheck className="h-6 w-6" />
                    </div>
                    <span className="text-xs font-semibold uppercase tracking-wider text-indigo-600">Virtual Employee</span>
                    <h1 className="mt-1 text-xl font-bold text-slate-900">AI-Powered Lead Research &amp; Verification</h1>
                    <h2 className="mt-1 text-sm font-semibold text-slate-800">Create Account</h2>
                    <p className="mt-1 text-xs text-slate-500">
                      Register for a workspace account to submit leads and track company intelligence research.
                    </p>
                  </div>

                  {regError && (
                    <div
                      role="alert"
                      className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700"
                    >
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>{regError}</span>
                    </div>
                  )}

                  {regResult ? (
                    <div className="space-y-4">
                      <div
                        role="status"
                        className="flex items-start gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900"
                      >
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                        <div className="space-y-1">
                          <p className="font-semibold">Account created for {regResult.user.email}</p>
                          <p>
                            {regResult.verification_email_sent
                              ? "Please check your email to verify your address before signing in."
                              : "You can now sign in with your email and password."}
                          </p>
                        </div>
                      </div>
                      <Link
                        to="/login"
                        onClick={(e) => handleFlipLinkClick(e, "login")}
                        className="flex w-full items-center justify-center rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700"
                      >
                        Continue to Sign In
                      </Link>
                    </div>
                  ) : (
                    <form onSubmit={(e) => void handleRegisterSubmit(e)} noValidate className="space-y-4">
                      <div>
                        <label htmlFor="reg-full-name" className="mb-1 block text-xs font-semibold text-slate-700">
                          Full Name
                        </label>
                        <input
                          id="reg-full-name"
                          name="full_name"
                          type="text"
                          autoComplete="name"
                          disabled={regSubmitting || !isRegister}
                          value={fullName}
                          onChange={(e) => setFullName(e.target.value)}
                          placeholder="Jane Doe"
                          className={AUTH_INPUT_CLASS}
                        />
                      </div>

                      <div>
                        <label htmlFor="reg-email" className="mb-1 block text-xs font-semibold text-slate-700">
                          Email Address
                        </label>
                        <input
                          id="reg-email"
                          name="email"
                          type="email"
                          autoComplete="email"
                          disabled={regSubmitting || !isRegister}
                          value={regEmail}
                          onChange={(e) => setRegEmail(e.target.value)}
                          placeholder="jane@company.com"
                          className={AUTH_INPUT_CLASS}
                        />
                      </div>

                      <div>
                        <label htmlFor="reg-password" className="mb-1 block text-xs font-semibold text-slate-700">
                          Password
                        </label>
                        <div className="relative">
                          <input
                            id="reg-password"
                            name="password"
                            type={showRegPassword ? "text" : "password"}
                            autoComplete="new-password"
                            disabled={regSubmitting || !isRegister}
                            value={regPassword}
                            onChange={(e) => setRegPassword(e.target.value)}
                            placeholder="Create a strong password"
                            className={`${AUTH_INPUT_CLASS} pr-10`}
                          />
                          <button
                            type="button"
                            onClick={() => setShowRegPassword((prev) => !prev)}
                            aria-label={showRegPassword ? "Hide password" : "Show password"}
                            className="absolute right-2.5 top-2 text-slate-400 hover:text-slate-600"
                          >
                            {showRegPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                          </button>
                        </div>
                        <PasswordStrengthMeter password={regPassword} />
                      </div>

                      <div>
                        <label htmlFor="reg-confirm-password" className="mb-1 block text-xs font-semibold text-slate-700">
                          Confirm Password
                        </label>
                        <div className="relative">
                          <input
                            id="reg-confirm-password"
                            name="confirm_password"
                            type={showConfirm ? "text" : "password"}
                            autoComplete="new-password"
                            disabled={regSubmitting || !isRegister}
                            value={confirmPassword}
                            onChange={(e) => setConfirmPassword(e.target.value)}
                            placeholder="Re-enter your password"
                            className={`${AUTH_INPUT_CLASS} pr-10`}
                          />
                          <button
                            type="button"
                            onClick={() => setShowConfirm((prev) => !prev)}
                            aria-label={showConfirm ? "Hide confirm password" : "Show confirm password"}
                            className="absolute right-2.5 top-2 text-slate-400 hover:text-slate-600"
                          >
                            {showConfirm ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                          </button>
                        </div>
                        {confirmPassword && regPassword !== confirmPassword && (
                          <p className="mt-1 text-xs text-rose-600">Passwords do not match.</p>
                        )}
                      </div>

                      <button
                        type="submit"
                        disabled={regSubmitting || !isRegister}
                        aria-busy={regSubmitting}
                        className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:cursor-not-allowed disabled:opacity-60"
                      >
                        {regSubmitting ? (
                          <>
                            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                            <span>Creating Account...</span>
                          </>
                        ) : (
                          <>
                            <UserPlus className="h-4 w-4" aria-hidden="true" />
                            <span>Create Account</span>
                          </>
                        )}
                      </button>
                    </form>
                  )}

                  <div className="border-t border-slate-200 pt-4 text-center text-xs text-slate-600">
                    Already have an account?{" "}
                    <Link
                      to="/login"
                      onClick={(e) => handleFlipLinkClick(e, "login")}
                      className="font-semibold text-indigo-600 hover:text-indigo-700 hover:underline"
                    >
                      Sign In
                    </Link>
                  </div>
                </div>
              )}
            </section>
          </div>
        </div>
      </div>
    </main>
  );
};
