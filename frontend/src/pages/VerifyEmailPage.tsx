import React, { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { AlertCircle, CheckCircle2, Loader2, MailCheck, ShieldCheck } from "lucide-react";
import { api, ApiError } from "../lib/api";

export const VerifyEmailPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const initialToken = searchParams.get("token") || "";
  const [token, setToken] = useState(initialToken);
  const [verifying, setVerifying] = useState(Boolean(initialToken));
  const [verifiedEmail, setVerifiedEmail] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!initialToken) return;
    let active = true;
    setVerifying(true);
    setErrorMsg(null);
    api
      .verifyEmail(initialToken)
      .then((res) => {
        if (active) setVerifiedEmail(res.email);
      })
      .catch((err) => {
        if (active) {
          setErrorMsg(err instanceof ApiError ? err.message : "Email verification failed.");
        }
      })
      .finally(() => {
        if (active) setVerifying(false);
      });
    return () => {
      active = false;
    };
  }, [initialToken]);

  const handleManualVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = token.trim();
    if (!cleaned) {
      setErrorMsg("Please enter a verification token.");
      return;
    }
    setVerifying(true);
    setErrorMsg(null);
    try {
      const res = await api.verifyEmail(cleaned);
      setVerifiedEmail(res.email);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Email verification failed.");
    } finally {
      setVerifying(false);
    }
  };

  return (
    <main className="login-background flex min-h-screen items-center justify-center px-4 py-8">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-xl shadow-indigo-950/5 sm:p-8">
        <div className="flex flex-col items-center text-center">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
            <ShieldCheck className="h-6 w-6" />
          </div>
          <h1 className="text-xl font-bold text-slate-900">Email Verification</h1>
          <p className="mt-1 text-xs text-slate-500">Confirm your email address to activate full account access.</p>
        </div>

        {verifying && (
          <div role="status" className="flex items-center justify-center gap-2 py-4 text-sm text-slate-600">
            <Loader2 className="h-4 w-4 animate-spin text-indigo-600" />
            <span>Verifying email token...</span>
          </div>
        )}

        {verifiedEmail && (
          <div className="space-y-4">
            <div role="status" className="flex items-start gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              <span>Your email address <b>{verifiedEmail}</b> has been verified.</span>
            </div>
            <Link
              to="/login"
              className="flex w-full items-center justify-center rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              Sign In
            </Link>
          </div>
        )}

        {errorMsg && (
          <div role="alert" className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {!verifying && !verifiedEmail && (
          <form onSubmit={(e) => void handleManualVerify(e)} className="space-y-4">
            <div>
              <label htmlFor="verify-token" className="mb-1 block text-xs font-semibold text-slate-700">
                Verification Token
              </label>
              <input
                id="verify-token"
                type="text"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="Paste verification token"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>
            <button
              type="submit"
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              <MailCheck className="h-4 w-4" />
              <span>Verify Email</span>
            </button>
          </form>
        )}

        <div className="border-t border-slate-200 pt-4 text-center text-xs text-slate-600">
          <Link to="/login" className="font-semibold text-indigo-600 hover:underline">
            Back to Sign In
          </Link>
        </div>
      </div>
    </main>
  );
};
