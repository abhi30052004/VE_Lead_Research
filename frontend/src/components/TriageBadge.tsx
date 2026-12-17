import React from "react";

interface Props {
  tier?: "LOW" | "MEDIUM" | "HIGH" | null;
  action?: string | null;
  insufficientData?: boolean;
  rule?: string | null;
}

export const TriageBadge: React.FC<Props> = ({ tier, action, insufficientData, rule }) => {
  if (!tier) {
    return (
      <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600">
        Pending
      </span>
    );
  }

  const styles =
    tier === "LOW"
      ? "bg-emerald-50 text-emerald-700 border-emerald-200"
      : tier === "MEDIUM"
      ? "bg-amber-50 text-amber-700 border-amber-200"
      : "bg-rose-50 text-rose-700 border-rose-200";

  return (
    <span
      title={rule ? `Rule: ${rule}` : undefined}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${styles}`}
    >
      <span>{tier}</span>
      {action && <span>· {action}</span>}
      {insufficientData && (
        <span className="rounded bg-amber-100/80 border border-amber-200 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
          Insufficient data
        </span>
      )}
    </span>
  );
};
