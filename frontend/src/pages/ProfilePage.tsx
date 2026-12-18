import React, { useState } from "react";
import {
  AlertCircle,
  BadgeCheck,
  Calendar,
  CheckCircle2,
  Eye,
  EyeOff,
  Info,
  KeyRound,
  Loader2,
  LogOut,
  Mail,
  Shield,
  Sparkles,
  User as UserIcon,
} from "lucide-react";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../contexts/AuthContext";
import { Dialog } from "../components/Dialog";
import { PasswordStrengthMeter } from "../components/PasswordStrengthMeter";

type ProfileTab = "profile" | "security" | "about";

function formatDate(iso?: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function getInitials(name?: string | null, email?: string | null): string {
  const parts = (name || "").trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (email || "U").slice(0, 2).toUpperCase();
}

export const ProfilePage: React.FC = () => {
  const { user, refreshUser, logout } = useAuth();
  const [activeTab, setActiveTab] = useState<ProfileTab>("profile");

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
  const [confirmLogout, setConfirmLogout] = useState(false);

  if (!user) return null;

  const handleDiscardProfile = () => {
    setFullName(user.full_name || "");
    setEmail(user.email || "");
    setProfileMsg(null);
  };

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
  const initials = getInitials(user.full_name, user.email);

  return (
    <div className="mx-auto max-w-3xl py-2">
      <h1 className="sr-only">Account Profile</h1>

      <div className="overflow-hidden rounded-3xl border border-slate-200/90 bg-white shadow-sm">
        {/* Top Cover Banner */}
        <div className="h-32 w-full bg-gradient-to-r from-slate-300 via-slate-200 to-indigo-100" />

        <div className="px-6 pb-6 sm:px-8 sm:pb-8">
          {/* Avatar + Top-right Action Pills */}
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="relative -mt-12">
              <div className="flex h-24 w-24 items-center justify-center rounded-full border-4 border-white bg-gradient-to-br from-indigo-600 to-violet-600 text-2xl font-bold tracking-tight text-white shadow-md">
                {initials}
              </div>
              <span
                aria-hidden="true"
                className="absolute right-1 bottom-1 flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-pink-500 text-white shadow-xs"
              >
                <Sparkles className="h-3 w-3" />
              </span>
            </div>

            <div className="flex items-center gap-2 pt-3">
              <button
                type="button"
                onClick={() => setActiveTab("security")}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
              >
                <Shield className="h-3.5 w-3.5 text-slate-500" />
                <span>Security</span>
              </button>
              <button
                type="button"
                onClick={() => setConfirmLogout(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:border-rose-200 hover:bg-rose-50 hover:text-rose-700"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span>Sign out</span>
              </button>
            </div>
          </div>

          {/* Identity Header */}
          <div className="mt-4">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-bold tracking-tight text-slate-900">{user.full_name}</h2>
              {user.is_email_verified && (
                <BadgeCheck aria-hidden="true" className="h-5 w-5 text-sky-500" />
              )}
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                  user.is_email_verified ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800"
                }`}
              >
                {user.is_email_verified ? "Verified" : "Unverified"}
              </span>
            </div>

            <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
              <span className="inline-flex items-center gap-1.5 break-all">
                <Mail className="h-3.5 w-3.5 text-slate-400" />
                {user.email}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Shield className="h-3.5 w-3.5 text-slate-400" />
                {roleLabel}
              </span>
              {user.created_at && (
                <span className="inline-flex items-center gap-1.5">
                  <Calendar className="h-3.5 w-3.5 text-slate-400" />
                  Joined {formatDate(user.created_at)}
                </span>
              )}
            </div>

            {user.pending_email && (
              <p className="mt-2 text-xs text-amber-700">Pending verification: {user.pending_email}</p>
            )}

            <div className="mt-3 flex flex-wrap gap-2">
              <span className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700">
                {roleLabel}
              </span>
              <span className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700">
                Lead Intelligence
              </span>
              {user.is_active && (
                <span className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700">
                  Active
                </span>
              )}
            </div>
          </div>

          {/* Navigation Tabs */}
          <nav aria-label="Profile sections" className="mt-6 flex gap-6 border-b border-slate-200">
            {([
              ["profile", "Profile", UserIcon],
              ["security", "Security", Shield],
              ["about", "About", Info],
            ] as const).map(([key, label, Icon]) => {
              const active = activeTab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setActiveTab(key)}
                  className={`-mb-px inline-flex items-center gap-1.5 border-b-2 pb-3 text-xs transition-colors ${
                    active
                      ? "border-slate-900 font-semibold text-slate-900"
                      : "border-transparent font-medium text-slate-500 hover:text-slate-800"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{label}</span>
                </button>
              );
            })}
          </nav>

          {/* Tab Content */}
          {activeTab === "profile" && (
            <section className="mt-6">
              {profileMsg && (
                <div
                  role={profileMsg.type === "err" ? "alert" : "status"}
                  className={`mb-5 flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${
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

              <form onSubmit={(e) => void handleProfileSave(e)} className="space-y-5">
                <div className="grid items-center gap-2 sm:grid-cols-[160px_1fr]">
                  <label htmlFor="profile-full-name" className="text-xs font-semibold text-slate-700">
                    Full Name
                  </label>
                  <input
                    id="profile-full-name"
                    type="text"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    disabled={savingProfile}
                    className="w-full rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-900 transition focus:border-slate-900 focus:bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                  />
                </div>

                <div className="grid items-center gap-2 sm:grid-cols-[160px_1fr]">
                  <label htmlFor="profile-email" className="text-xs font-semibold text-slate-700">
                    Email Address
                  </label>
                  <input
                    id="profile-email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    disabled={savingProfile}
                    className="w-full rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-sm text-slate-900 transition focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                  />
                </div>

                {user.username && (
                  <div className="grid items-center gap-2 sm:grid-cols-[160px_1fr]">
                    <span className="text-xs font-semibold text-slate-700">Username</span>
                    <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-600">
                      <span>@{user.username}</span>
                      <CheckCircle2 className="h-4 w-4 text-emerald-500" aria-hidden="true" />
                    </div>
                  </div>
                )}

                <p className="text-xs text-slate-500">
                  Changing your email address requires verifying the new email before it takes effect.
                </p>

                <div className="flex items-center justify-end gap-2.5 border-t border-slate-100 pt-5">
                  <button
                    type="button"
                    onClick={handleDiscardProfile}
                    disabled={savingProfile}
                    className="rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
                  >
                    Discard
                  </button>
                  <button
                    type="submit"
                    disabled={savingProfile}
                    className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-60"
                  >
                    {savingProfile && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                    <span>{savingProfile ? "Saving..." : "Save Changes"}</span>
                  </button>
                </div>
              </form>
            </section>
          )}

          {activeTab === "security" && (
            <section className="mt-6">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">Change Password</h3>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Updating your password revokes all other active sessions automatically.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setShowPasswords((v) => !v)}
                  className="inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-700"
                >
                  {showPasswords ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                  <span>{showPasswords ? "Hide" : "Show"}</span>
                </button>
              </div>

              {passwordMsg && (
                <div
                  role={passwordMsg.type === "err" ? "alert" : "status"}
                  className={`mt-4 flex items-start gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${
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

              <form onSubmit={(e) => void handlePasswordChange(e)} className="mt-5 space-y-4">
                <div className="grid items-center gap-2 sm:grid-cols-[160px_1fr]">
                  <label htmlFor="pw-current" className="text-xs font-semibold text-slate-700">
                    Current Password
                  </label>
                  <input
                    id="pw-current"
                    type={showPasswords ? "text" : "password"}
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    disabled={savingPassword}
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                  />
                </div>

                <div className="grid items-start gap-2 sm:grid-cols-[160px_1fr]">
                  <label htmlFor="pw-new" className="pt-2.5 text-xs font-semibold text-slate-700">
                    New Password
                  </label>
                  <div>
                    <input
                      id="pw-new"
                      type={showPasswords ? "text" : "password"}
                      autoComplete="new-password"
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      disabled={savingPassword}
                      className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                    />
                    <PasswordStrengthMeter password={newPassword} />
                  </div>
                </div>

                <div className="grid items-center gap-2 sm:grid-cols-[160px_1fr]">
                  <label htmlFor="pw-confirm" className="text-xs font-semibold text-slate-700">
                    Confirm New Password
                  </label>
                  <input
                    id="pw-confirm"
                    type={showPasswords ? "text" : "password"}
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    disabled={savingPassword}
                    className="w-full rounded-xl border border-slate-200 px-3.5 py-2.5 text-sm text-slate-900 focus:border-slate-900 focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                  />
                </div>

                <div className="flex justify-end border-t border-slate-100 pt-5">
                  <button
                    type="submit"
                    disabled={savingPassword}
                    className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white transition hover:bg-slate-800 disabled:opacity-60"
                  >
                    {savingPassword ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <KeyRound className="h-3.5 w-3.5" />}
                    <span>{savingPassword ? "Updating..." : "Change Password"}</span>
                  </button>
                </div>
              </form>
            </section>
          )}

          {activeTab === "about" && (
            <section className="mt-6 space-y-4 text-sm">
              <div className="grid gap-2 sm:grid-cols-[160px_1fr]">
                <span className="text-xs font-semibold text-slate-700">Account Role</span>
                <span className="text-slate-900">{roleLabel}</span>
              </div>
              <div className="grid gap-2 sm:grid-cols-[160px_1fr]">
                <span className="text-xs font-semibold text-slate-700">Account Created</span>
                <span className="text-slate-700">{formatDate(user.created_at)}</span>
              </div>
              <div className="grid gap-2 sm:grid-cols-[160px_1fr]">
                <span className="text-xs font-semibold text-slate-700">Last Sign-in</span>
                <span className="text-slate-700">{formatDate(user.last_login_at)}</span>
              </div>
              <div className="grid gap-2 sm:grid-cols-[160px_1fr]">
                <span className="text-xs font-semibold text-slate-700">Account ID</span>
                <span className="font-mono text-xs text-slate-500">{user.id}</span>
              </div>
            </section>
          )}
        </div>
      </div>
      {confirmLogout && (
        <Dialog titleId="profile-logout-dialog-title" onClose={() => setConfirmLogout(false)}>
          <div className="space-y-4">
            <h2 id="profile-logout-dialog-title" className="text-base font-semibold text-slate-900">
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
