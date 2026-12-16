import React from "react";
import { Check, Circle } from "lucide-react";

export interface PasswordCheck {
  label: string;
  met: boolean;
}

export function evaluatePasswordStrength(password: string): {
  checks: PasswordCheck[];
  score: number;
  strengthLabel: string;
  isStrong: boolean;
} {
  const checks: PasswordCheck[] = [
    { label: "Uppercase letter", met: /[A-Z]/.test(password) },
    { label: "Lowercase letter", met: /[a-z]/.test(password) },
    { label: "Number", met: /\d/.test(password) },
    { label: "Special character", met: /[^A-Za-z0-9\s]/.test(password) },
  ];
  const score = checks.filter((c) => c.met).length;
  const strengthLabel =
    score <= 1 ? "Weak" : score === 2 ? "Fair" : score === 3 ? "Good" : "Strong";
  return { checks, score, strengthLabel, isStrong: score === 4 };
}

export const PasswordStrengthMeter: React.FC<{ password: string }> = ({ password }) => {
  if (!password) return null;
  const { checks, score, strengthLabel } = evaluatePasswordStrength(password);
  const barColors = [
    "bg-rose-500",
    "bg-rose-500",
    "bg-amber-500",
    "bg-indigo-600",
    "bg-emerald-600",
  ];
  const activeColor = barColors[score] || "bg-slate-200";

  return (
    <div className="mt-2 space-y-2 rounded-lg border border-slate-200 bg-slate-50/80 p-3 text-xs">
      <div className="flex items-center justify-between">
        <span className="font-medium text-slate-600">Password strength</span>
        <span className="font-semibold text-slate-800">{strengthLabel}</span>
      </div>
      <div className="grid grid-cols-4 gap-1" aria-hidden="true">
        {[1, 2, 3, 4].map((idx) => (
          <div
            key={idx}
            className={`h-1.5 rounded-full transition-colors ${idx <= score ? activeColor : "bg-slate-200"}`}
          />
        ))}
      </div>
      <ul className="grid grid-cols-1 gap-1 sm:grid-cols-2">
        {checks.map((c) => (
          <li key={c.label} className={`flex items-center gap-1.5 ${c.met ? "text-emerald-700" : "text-slate-500"}`}>
            {c.met ? <Check className="h-3.5 w-3.5 shrink-0" /> : <Circle className="h-3 w-3 shrink-0" />}
            <span>{c.label}</span>
          </li>
        ))}
      </ul>
    </div>
  );
};
