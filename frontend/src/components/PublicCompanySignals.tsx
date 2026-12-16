import { GitBranch } from "lucide-react";
import type { CompanyReportData, ReportSource } from "../lib/api";

type Reveal = (reference: string) => void;

const formatDate = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value.slice(0, 10) : date.toISOString().slice(0, 10);
};

export function PublicCompanySignals({
  report,
  onReveal,
}: {
  report: CompanyReportData;
  onReveal: Reveal;
}) {
  const signals = report.public_company_signals;
  if (!signals) return null;

  const sources = new Map<string, ReportSource>(report.sources.map((s) => [s.reference, s]));

  return (
    <section
      aria-labelledby="public-company-signals-heading"
      className="rounded-2xl border border-slate-200 bg-white p-3 sm:p-4"
    >
      <div className="flex items-center gap-2.5">
        <GitBranch aria-hidden className="size-5 shrink-0 text-slate-700" />
        <div className="min-w-0">
          <h3 id="public-company-signals-heading" className="text-base font-semibold text-slate-900">
            Public Company Signals
          </h3>
          {signals.organization ? (
            <p className="break-words text-sm text-slate-600">
              GitHub organization:{" "}
              {signals.organization_url ? (
                <a
                  href={signals.organization_url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-indigo-700 underline underline-offset-2 hover:text-indigo-900"
                >
                  {signals.organization}
                </a>
              ) : (
                signals.organization
              )}
            </p>
          ) : (
            <p className="text-sm text-slate-600">Public technical activity</p>
          )}
        </div>
      </div>

      {signals.items.length > 0 ? (
        <ul className="mt-3 divide-y divide-slate-100 text-sm">
          {signals.items.map((item) => {
            const primaryRef = item.references.find((ref) => sources.has(ref));
            return (
              <li key={`${item.organization}-${item.repository}-${item.url}`} className="py-2.5 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noreferrer"
                    className="font-medium text-indigo-700 underline underline-offset-2 hover:text-indigo-900"
                  >
                    {item.organization}/{item.repository}
                  </a>
                  <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
                    {item.last_pushed_at && <span>Last pushed {formatDate(item.last_pushed_at)}</span>}
                    {primaryRef && (
                      <button
                        type="button"
                        onClick={() => onReveal(primaryRef)}
                        className="text-indigo-700 underline underline-offset-2 hover:text-indigo-900"
                      >
                        View evidence
                      </button>
                    )}
                  </div>
                </div>
                {item.description && <p className="mt-1 text-slate-700">{item.description}</p>}
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="mt-3 text-sm text-slate-600">
          {signals.reason || "No corroborated public technical signals were collected for this run."}
        </p>
      )}
    </section>
  );
}
