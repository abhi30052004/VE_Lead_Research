import React, { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Eye, EyeOff, Loader2, Lock, UserPlus } from "lucide-react";
import { api, ApiError, type LoginResponse, type RegisterResponse } from "../lib/api";
import { useOptionalAuth } from "../contexts/AuthContext";
import { PasswordStrengthMeter } from "./PasswordStrengthMeter";
import veLogo from "../assets/ve-logo.png";
import veLoginHero from "../assets/ve-login-hero.jpg";
import { BlurText } from "./reactbits/BlurText";
import { FadeContent } from "./reactbits/FadeContent";
import { RisingInk } from "./reactbits/RisingInk";
import { SpotlightCard } from "./reactbits/SpotlightCard";
import { StippleGradient } from "./reactbits/StippleGradient";
import { TextMorph } from "./reactbits/TextMorph";

export type AuthFlipMode = "login" | "register";

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const FLIP_DURATION_MS = 550;
const AUTH_INPUT_CLASS =
  "w-full rounded-lg border border-[#00C4A7]/35 bg-white/15 px-3.5 py-2 text-sm text-white placeholder:text-slate-300/80 backdrop-blur-sm transition focus:border-[#00E5B8] focus:bg-white/25 focus:outline-none focus:ring-2 focus:ring-[#00E5B8]/50 focus-visible:outline-none disabled:opacity-50";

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
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden bg-slate-950 px-4 py-8 sm:py-12">
      {/* Stipple Gradient Background */}
      <StippleGradient
        topLeftColor="#38BDF8"
        bottomRightColor="#1E40AF"
        backgroundColor="#0A0A0A"
        levels={5}
        pixelSize={1.2}
        warp={0.8}
        speed={0.5}
        interactive={true}
      />

      {/* Unified Floating Borderless Glassmorphic Two-Column Card */}
      <FadeContent durationMs={350} className="relative z-10 w-full max-w-4xl">
      <div className="grid w-full grid-cols-1 overflow-hidden rounded-3xl bg-slate-950/25 p-2.5 shadow-2xl shadow-slate-950/50 backdrop-blur-2xl sm:p-3.5 lg:grid-cols-12 lg:gap-3">
        {/* Right Column (lg): Auth Form (3D Flip Card) */}
        <div className="flex flex-col justify-center lg:order-2 lg:col-span-6">
          <div className="auth-flip-scene">
            <div className="auth-flip-card min-h-[580px]" data-flipped={isRegister ? "true" : "false"}>
              {/* Front Face: Sign In */}
              <section
                aria-hidden={isRegister}
                className={`auth-flip-face flex min-h-[580px] flex-col justify-center rounded-2xl bg-white/10 p-5 backdrop-blur-xl sm:p-7 ${
                  isRegister ? "pointer-events-none" : ""
                }`}
              >
                {renderFront && (
                  <div className="space-y-5">
                    <div className="flex flex-col items-center text-center">
                      <img
                        src={veLogo}
                        alt="Virtual Employee"
                        className="mb-3 h-11 w-11 rounded-2xl object-contain shadow-sm lg:hidden"
                      />
                      <h1 className="text-2xl font-bold tracking-tight text-white">Sign In</h1>
                      <p className="mt-1 text-xs text-slate-200/85">
                        Virtual Employee · AI-Powered Lead Research &amp; Verification
                      </p>
                    </div>

                  {effectiveNotice && (
                    <div
                      role="alert"
                      className="flex items-start gap-2 rounded-lg bg-rose-500/20 px-3.5 py-2.5 text-xs text-rose-100 backdrop-blur-sm"
                    >
                      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                      <span>{effectiveNotice}</span>
                    </div>
                  )}

                  <form onSubmit={(e) => void handleLoginSubmit(e)} noValidate className="space-y-4">
                    <div>
                      <label htmlFor="login-username" className="mb-1 block text-xs font-semibold text-slate-100">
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
                        <label htmlFor="login-password" className="block text-xs font-semibold text-slate-100">
                          Password
                        </label>
                        <Link to="/forgot-password" className="text-xs font-medium text-teal-300 hover:text-teal-200 hover:underline">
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
                          className="absolute right-2.5 top-2 text-slate-300 hover:text-white"
                        >
                          {showLoginPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                        </button>
                      </div>
                    </div>

                    <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-200">
                      <input
                        type="checkbox"
                        checked={rememberMe}
                        disabled={loginSubmitting || isRegister}
                        onChange={(e) => setRememberMe(e.target.checked)}
                        className="h-4 w-4 rounded border-white/30 bg-white/15 text-teal-400 focus:ring-teal-400"
                      />
                      <span>Remember me on this device</span>
                    </label>

                    <button
                      type="submit"
                      disabled={loginSubmitting || isRegister}
                      aria-busy={loginSubmitting}
                      className="flex w-full items-center justify-center gap-2 rounded-lg bg-white px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-teal-50 disabled:cursor-not-allowed disabled:opacity-60"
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

                  <div className="border-t border-white/15 pt-4 text-center text-xs text-slate-200">
                    Don&apos;t have an account?{" "}
                    <Link
                      to="/register"
                      onClick={(e) => handleFlipLinkClick(e, "register")}
                      className="font-semibold text-teal-300 hover:text-teal-200 hover:underline"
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
              className={`auth-flip-face auth-flip-face--back flex min-h-[580px] flex-col justify-center rounded-2xl bg-white/10 p-5 backdrop-blur-xl sm:p-7 ${
                !isRegister ? "pointer-events-none" : ""
              }`}
            >
              {renderBack && (
                <div className="space-y-4">
                  <div className="flex flex-col items-center text-center">
                    <img
                      src={veLogo}
                      alt="Virtual Employee"
                      className="mb-3 h-11 w-11 rounded-2xl object-contain shadow-sm lg:hidden"
                    />
                    <h2 className="text-2xl font-bold tracking-tight text-white">Create Account</h2>
                    <p className="mt-1 text-xs text-slate-200/85">
                      Register for a Virtual Employee workspace account to submit leads and track research.
                    </p>
                  </div>

                  {regError && (
                    <div
                      role="alert"
                      className="flex items-start gap-2 rounded-lg bg-rose-500/20 px-3.5 py-2.5 text-xs text-rose-100 backdrop-blur-sm"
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
                        className="flex w-full items-center justify-center rounded-lg bg-white px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-teal-50"
                      >
                        Continue to Sign In
                      </Link>
                    </div>
                  ) : (
                    <form onSubmit={(e) => void handleRegisterSubmit(e)} noValidate className="space-y-4">
                      <div>
                        <label htmlFor="reg-full-name" className="mb-1 block text-xs font-semibold text-slate-100">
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
                        <label htmlFor="reg-email" className="mb-1 block text-xs font-semibold text-slate-100">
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
                        <label htmlFor="reg-password" className="mb-1 block text-xs font-semibold text-slate-100">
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
                            className="absolute right-2.5 top-2 text-slate-300 hover:text-white"
                          >
                            {showRegPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                          </button>
                        </div>
                        <PasswordStrengthMeter password={regPassword} />
                      </div>

                      <div>
                        <label htmlFor="reg-confirm-password" className="mb-1 block text-xs font-semibold text-slate-100">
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
                            className="absolute right-2.5 top-2 text-slate-300 hover:text-white"
                          >
                            {showConfirm ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                          </button>
                        </div>
                        {confirmPassword && regPassword !== confirmPassword && (
                          <p className="mt-1 text-xs text-rose-300">Passwords do not match.</p>
                        )}
                      </div>

                      <button
                        type="submit"
                        disabled={regSubmitting || !isRegister}
                        aria-busy={regSubmitting}
                        className="flex w-full items-center justify-center gap-2 rounded-lg bg-white px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-teal-50 disabled:cursor-not-allowed disabled:opacity-60"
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

                  <div className="border-t border-white/15 pt-4 text-center text-xs text-slate-200">
                    Already have an account?{" "}
                    <Link
                      to="/login"
                      onClick={(e) => handleFlipLinkClick(e, "login")}
                      className="font-semibold text-teal-300 hover:text-teal-200 hover:underline"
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

        {/* Left Column (lg): Transparent Hero Panel over Background StippleGradient */}
        <aside className="hidden lg:order-1 lg:col-span-6 lg:block">
          <SpotlightCard
            spotlightColor="rgba(0, 196, 167, 0.18)"
            className="min-h-[580px] rounded-2xl bg-transparent"
          >
            <img
              src={veLoginHero}
              alt=""
              aria-hidden="true"
              className="absolute inset-0 h-full w-full object-cover opacity-35 mix-blend-screen"
            />
            <div
              aria-hidden="true"
              className="absolute inset-0 bg-gradient-to-t from-slate-950/45 via-transparent to-transparent"
            />

            {/* Top-Left Virtual Employee Logo Badge + Centered Headline */}
            <div className="relative z-10 flex min-h-[580px] flex-col p-5">
              <div className="flex justify-start">
                <div className="flex items-center gap-2 rounded-2xl bg-slate-950/50 px-3 py-1.5 backdrop-blur-md">
                  <img
                    src={veLogo}
                    alt="Virtual Employee logo"
                    className="h-7 w-7 rounded-lg object-contain"
                  />
                  <span className="text-xs font-semibold tracking-wide text-white">Virtual Employee</span>
                </div>
              </div>

              {/* Centered Editorial Headline with Rising Ink 3D Extrusion */}
              <div className="my-auto px-4 pb-8 text-center text-white">
                <p className="mb-3 inline-block rounded-full bg-white/10 px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.22em] text-white/90 backdrop-blur-sm">
                  <BlurText text="Enterprise Lead Intelligence" delayMs={45} />
                </p>
                <RisingInk
                  text={"Verify Every Lead\nwith Confidence"}
                  color="#FFFFFF"
                  colors={["#00E5B8", "#1E40AF"]}
                  extrusion="solid"
                  plates={7}
                  lift={0.36}
                  radius={1.4}
                  perspective={0.85}
                  angle={35}
                  stiffness={1.0}
                  damping={0.5}
                  pop={0.75}
                  shadow={0.49}
                  area="parent"
                  intro={true}
                  className="text-3xl sm:text-4xl"
                />
                <div className="mt-5 font-display text-xl font-normal tracking-[-0.04em] sm:text-2xl">
                  <TextMorph
                    words={[
                      "Company Signals",
                      "Social Presence",
                      "Verified Evidence",
                      "Deep Intelligence",
                    ]}
                    textColor="#FAFAFA"
                    morphColor="#00E5B8"
                    tint={0.28}
                    interval={3.2}
                    duration={1.35}
                    stagger={0.2}
                    staggerFrom="start"
                    travel={0.35}
                    goo={0.055}
                    swell={0.008}
                    softness={0.55}
                    scale={0.025}
                    mode="liquid"
                  />
                </div>
              </div>
            </div>
          </SpotlightCard>
        </aside>
      </div>
      </FadeContent>
    </main>
  );
};
