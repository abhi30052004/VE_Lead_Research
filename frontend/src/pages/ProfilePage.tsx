import React, { useState } from "react";
import {
  AlertCircle,
  BadgeCheck,
  Calendar,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  LogOut,
  Mail,
  Shield,
  User as UserIcon,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../contexts/AuthContext";
import { PasswordStrengthMeter } from "../components/PasswordStrengthMeter";

function formatDate(iso?: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export const ProfilePage: React.FC = () => {
  const { user, refreshUser, logout } = useAuth();

  const [fullName, setFullName] = useState(user?.full_name || "");
  const [email, setEmail] = useState(user?.email || "");
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileMsg, setProfileMsg] = useState<{ type: "ok" | "warn" | "err"; text: string } | null>(null);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPasswords, setShowPasswords] = useState(false);
  const [savingPassword, setSavingPassword] = useState(false);
  const [passwordMsg, setPasswordMsg] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  if (!user) return null;

  const handleProfileSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanedName = fullName.trim();
    const cleanedEmail = email.trim().toLowerCase();
    if (cleanedName.length < 2) {
      setProfileMsg({ type: "err", text: "Full name must be at least 2 characters." });
      return;
    }

    setSavingProfile(true);
    setProfileMsg(null);
    try {
      const res = await api.updateProfile({
        full_name: cleanedName,
        email: cleanedEmail !== user.email.toLowerCase() ? cleanedEmail : undefined,
      });
      await refreshUser();
      setProfileMsg({
        type: res.email_change_pending && !res.verification_email_sent ? "warn" : "ok",
        text: res.message,
      });
    } catch (err) {
      setProfileMsg({
        type: "err",
        text: err instanceof ApiError ? err.message : "Could not update profile.",
      });
    } finally {
      setSavingProfile(false);
    }
  };

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!currentPassword) {
      setPasswordMsg({ type: "err", text: "Enter your current password." });
      return;
    }
    if (!newPassword) {
      setPasswordMsg({ type: "err", text: "Enter a new password." });
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordMsg({ type: "err", text: "New passwords do not match." });
      return;
    }

    setSavingPassword(true);
    setPasswordMsg(null);
    try {
      const res = await api.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPasswordMsg({
        type: "ok",
        text: `Password updated successfully.${res.revoked_sessions ? ` Revoked ${res.revoked_sessions} other session(s).` : ""}`,
      });
    } catch (err) {
      setPasswordMsg({
        type: "err",
        text: err instanceof ApiError ? err.message : "Could not change password.",
      });
    } finally {
      setSavingPassword(false);
    }
  };

  const roleLabel = user.role === "admin" ? "Administrator" : "User";

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Account Profile</h1>
          <p className="text-sm text-slate-500">Manage your account details, email verification, and password security.</p>
        </div>
        <button
          type="button"
          onClick={logout}
          className="inline-flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-2 text-sm font-semibold text-rose-700 transition hover:bg-rose-100"
        >
          <LogOut className="h-4 w-4" />
          <span>Sign out</span>
        </button>
      </div>

      {/* Account Summary */}
      <section className="grid gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-xs sm:grid-cols-2 lg:grid-cols-4">
        <div className="space-y-1">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <UserIcon className="h-3.5 w-3.5" /> Full Name
          </div>
          <div className="text-sm font-semibold text-slate-900">{user.full_name}</div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <Mail className="h-3.5 w-3.5" /> Email Address
          </div>
          <div className="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-slate-900">
            <span className="break-all">{user.email}</span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                user.is_email_verified ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800"
              }`}
            >
              <BadgeCheck className="h-3 w-3" />
              {user.is_email_verified ? "Verified" : "Unverified"}
            </span>
          </div>
          {user.pending_email && (
            <p className="text-xs text-amber-700">Pending verification: {user.pending_email}</p>
          )}
        </div>
        <div className="space-y-1">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <Shield className="h-3.5 w-3.5" /> Account Role
          </div>
          <div>
            <span className="inline-flex rounded-md bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
              {roleLabel}
            </span>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center gap-1.5 text-xs font-medium text-slate-500">
            <Calendar className="h-3.5 w-3.5" /> Account Created
          </div>
          <div className="text-xs font-medium text-slate-700">{formatDate(user.created_at)}</div>
          {user.last_login_at && (
            <div className="text-[11px] text-slate-500">Last sign-in: {formatDate(user.last_login_at)}</div>
          )}
        </div>
      </section>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Edit Profile */}
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
          <h2 className="text-base font-semibold text-slate-900">Personal Details</h2>
          <p className="mt-1 text-xs text-slate-500">
            Changing your email address requires verifying the new email before it takes effect.
          </p>

          {profileMsg && (
            <div
              role={profileMsg.type === "err" ? "alert" : "status"}
              className={`mt-4 flex items-start gap-2 rounded-lg border px-3 py-2.5 text-xs ${
                profileMsg.type === "err"
                  ? "border-rose-200 bg-rose-50 text-rose-700"
                  : profileMsg.type === "warn"
                  ? "border-amber-200 bg-amber-50 text-amber-900"
                  : "border-emerald-200 bg-emerald-50 text-emerald-800"
              }`}
            >
              {profileMsg.type === "err" ? (
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              )}
              <span>{profileMsg.text}</span>
            </div>
          )}

          <form onSubmit={(e) => void handleProfileSave(e)} className="mt-4 space-y-4">
            <div>
              <label htmlFor="profile-full-name" className="mb-1 block text-xs font-semibold text-slate-700">
                Full Name
              </label>
              <input
                id="profile-full-name"
                type="text"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                disabled={savingProfile}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>

            <div>
              <label htmlFor="profile-email" className="mb-1 block text-xs font-semibold text-slate-700">
                Email Address
              </label>
              <input
                id="profile-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={savingProfile}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>

            <button
              type="submit"
              disabled={savingProfile}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-60"
            >
              {savingProfile && <Loader2 className="h-4 w-4 animate-spin" />}
              <span>{savingProfile ? "Saving..." : "Save Profile"}</span>
            </button>
          </form>
        </section>

        {/* Change Password */}
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-slate-900">Change Password</h2>
            <button
              type="button"
              onClick={() => setShowPasswords((v) => !v)}
              className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-700"
            >
              {showPasswords ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              <span>{showPasswords ? "Hide" : "Show"}</span>
            </button>
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Updating your password revokes all other active sessions automatically.
          </p>

          {passwordMsg && (
            <div
              role={passwordMsg.type === "err" ? "alert" : "status"}
              className={`mt-4 flex items-start gap-2 rounded-lg border px-3 py-2.5 text-xs ${
                passwordMsg.type === "err"
                  ? "border-rose-200 bg-rose-50 text-rose-700"
                  : "border-emerald-200 bg-emerald-50 text-emerald-800"
              }`}
            >
              {passwordMsg.type === "err" ? (
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              )}
              <span>{passwordMsg.text}</span>
            </div>
          )}

          <form onSubmit={(e) => void handlePasswordChange(e)} className="mt-4 space-y-4">
            <div>
              <label htmlFor="pw-current" className="mb-1 block text-xs font-semibold text-slate-700">
                Current Password
              </label>
              <input
                id="pw-current"
                type={showPasswords ? "text" : "password"}
                autoComplete="current-password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                disabled={savingPassword}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>

            <div>
              <label htmlFor="pw-new" className="mb-1 block text-xs font-semibold text-slate-700">
                New Password
              </label>
              <input
                id="pw-new"
                type={showPasswords ? "text" : "password"}
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                disabled={savingPassword}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
              <PasswordStrengthMeter password={newPassword} />
            </div>

            <div>
              <label htmlFor="pw-confirm" className="mb-1 block text-xs font-semibold text-slate-700">
                Confirm New Password
              </label>
              <input
                id="pw-confirm"
                type={showPasswords ? "text" : "password"}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                disabled={savingPassword}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>

            <button
              type="submit"
              disabled={savingPassword}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 disabled:opacity-60"
            >
              {savingPassword ? <Loader2 className="h-4 w-4 animate-spin" /> : <KeyRound className="h-4 w-4" />}
              <span>{savingPassword ? "Updating..." : "Change Password"}</span>
            </button>
          </form>
        </section>
      </div>
    </div>
  );
};
