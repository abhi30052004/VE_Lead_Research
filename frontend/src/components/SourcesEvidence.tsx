import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type CompanyReportData, type ReportFinding, type ReportSource, type SourceActivity } from "../lib/api";
import { PageLoader } from "./PageLoader";

export const statusStyles: Record<ReportFinding["status"], [string, string]> = {
  VERIFIED: ["Verified", "bg-emerald-50 text-emerald-800"],
  PARTIALLY_VERIFIED: ["Partially verified", "bg-sky-50 text-sky-800"],
  CONFLICTING: ["Conflicting", "bg-rose-50 text-rose-800"],
  INFERRED: ["Inferred", "bg-violet-50 text-violet-800"],
  UNKNOWN: ["Unknown", "bg-slate-100 text-slate-700"],
};

const activityStyles: Record<SourceActivity["status"], [string, string]> = {
  SUCCESS: ["Success", "bg-emerald-50 text-emerald-800"],
  PARTIAL: ["Partial", "bg-amber-50 text-amber-900"],
  RESTRICTED: ["Restricted", "bg-amber-50 text-amber-900"],
  NOT_FOUND: ["Nothing found", "bg-slate-100 text-slate-700"],
  NOT_CONFIGURED: ["Not configured", "bg-slate-100 text-slate-700"],
  DISABLED: ["Disabled", "bg-slate-100 text-slate-700"],
  QUOTA_EXCEEDED: ["Quota exceeded", "bg-rose-50 text-rose-800"],
  FAILED: ["Failed", "bg-rose-50 text-rose-800"],
};

const isWebUrl = (url: string) => /^https?:\/\//i.test(url);
const fieldClass = "rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-900";

export function SourceLink({ source, label }: { source: ReportSource; label?: string }) {
  if (!isWebUrl(source.url)) return <span>{label || source.reference}</span>;
  return (
    <a
      className="break-words text-indigo-700 underline underline-offset-2 hover:text-indigo-900"
      href={source.url}
      target="_blank"
      rel="noreferrer"
      title={source.title}
    >
      {label || source.reference}
    </a>
  );
}

function Favicon({ url }: { url: string }) {
  const [failed, setFailed] = useState(false);
  if (failed || !isWebUrl(url)) return null;
  // Loaded from the source itself, so no third party learns which companies are researched.
  return (
    <img
      src={`${new URL(url).origin}/favicon.ico`}
      alt=""
      width={16}
      height={16}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="mt-0.5 size-4 shrink-0"
    />
  );
}

export function SourcesEvidence({ report }: { report: CompanyReportData }) {
  const activity = report.source_activity ?? [];
  const totals = report.source_summary;
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(false);
  const evidence = useQuery({
    queryKey: ["job-evidence", report.job.id],
    queryFn: () => api.getJobEvidence(report.job.id),
    enabled: open && report.sources.length > 0,
  });
  if (!report.sources.length && !activity.length) return null;

  const records = new Map(evidence.data?.map((record) => [record.id, record]));
  const supports = new Map<string, string[]>();
  const sections = [...report.sections, ...(report.intelligence_sections ?? [])];
  for (const finding of [...report.verification, ...sections.flatMap((section) => section.findings)]) {
    for (const ref of finding.references) {
      const labels = supports.get(ref) ?? [];
      if (!labels.includes(finding.label)) supports.set(ref, [...labels, finding.label]);
    }
  }
  const categories = [...new Set([...activity.map((row) => row.category), ...report.sources.map((source) => source.category ?? "Other")])].sort();
  const statuses = [...new Set(activity.map((row) => row.status))];
  const text = search.trim().toLowerCase();
  const rows = activity.filter((row) => (!category || row.category === category) && (!status || row.status === status));
  const cards = report.sources.filter(
    (source) =>
      (!category || (source.category ?? "Other") === category) &&
      (!text || `${source.title} ${source.url} ${source.provider ?? ""}`.toLowerCase().includes(text)),
  );

  return (
    <section aria-labelledby="sources-evidence-heading" className="space-y-3">
      <h3 id="sources-evidence-heading" className="text-base font-semibold text-slate-900">Research Sources &amp; Evidence</h3>
      {totals ? (
        <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
          {([
            ["Attempted", totals.attempted],
            ["Successful", totals.successful],
            ["Partial", totals.partial],
            ["Restricted", totals.restricted],
            ["Failed", totals.failed],
            ["Nothing found", totals.not_found],
            ["Verified evidence", totals.verified_evidence],
          ] as const).map(([label, value]) => (
            <div key={label} className="rounded-lg bg-slate-50 p-2.5">
              <dt className="text-xs text-slate-600">{label}</dt>
              <dd className="text-lg font-semibold tabular-nums text-slate-900">{value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="text-sm text-slate-600">Source attempts were not recorded for this run.</p>
      )}

      <div className="flex flex-wrap gap-3">
        <label className="text-xs text-slate-700">
          <span className="mb-1 block">Category</span>
          <select value={category} onChange={(event) => setCategory(event.target.value)} className={fieldClass}>
            <option value="">All categories</option>
            {categories.map((name) => <option key={name}>{name}</option>)}
          </select>
        </label>
        {statuses.length > 0 && (
          <label className="text-xs text-slate-700">
            <span className="mb-1 block">Attempt status</span>
            <select value={status} onChange={(event) => setStatus(event.target.value)} className={fieldClass}>
              <option value="">All statuses</option>
              {statuses.map((name) => <option key={name} value={name}>{activityStyles[name][0]}</option>)}
            </select>
          </label>
        )}
        <label className="text-xs text-slate-700">
          <span className="mb-1 block">Search evidence</span>
          <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} className={fieldClass} />
        </label>
      </div>

      {activity.length > 0 && (
        <ul aria-label="Sources attempted" className="divide-y divide-slate-100 rounded-lg border border-slate-200 text-sm">
          {rows.map((row) => (
            <li key={`${row.category}-${row.source}`} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-3 py-2">
              <span className="font-medium text-slate-900">{row.source}</span>
              <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${activityStyles[row.status][1]}`}>{activityStyles[row.status][0]}</span>
              <span className="text-xs text-slate-600">
                {row.category}
                {row.attempts > 0 && ` · ${row.succeeded} of ${row.attempts} call${row.attempts === 1 ? "" : "s"} succeeded`}
                {row.from_cache > 0 && ` · ${row.from_cache} from cache`}
              </span>
              {row.reason && <span className="w-full text-xs text-slate-600">{row.reason}</span>}
            </li>
          ))}
          {rows.length === 0 && <li className="px-3 py-2 text-slate-600">No attempted source matches these filters.</li>}
        </ul>
      )}

      {report.sources.length > 0 && (
        <details className="rounded-lg border border-slate-200 p-3" onToggle={(event) => setOpen(event.currentTarget.open)}>
          <summary className="cursor-pointer font-medium text-slate-900">Evidence sources ({cards.length})</summary>
          {evidence.isLoading && open && <div className="mt-2"><PageLoader inline label="Loading evidence records..." /></div>}
          {evidence.error && <p role="alert" className="mt-2 text-xs text-rose-700">{evidence.error.message}</p>}
          <ul className="mt-2 divide-y divide-slate-100 text-sm">
            {cards.map((source) => (
              <li key={source.reference} className="flex gap-2 py-2">
                {open && <Favicon url={source.url} />}
                <div className="min-w-0 space-y-1">
                  <SourceLink source={source} label={`${source.reference} — ${source.title}`} />
                  <p className="break-all text-xs text-slate-600">{source.url}</p>
                  <p className="text-xs text-slate-600">
                    <span className={`rounded px-1.5 py-0.5 font-medium ${statusStyles[source.status][1]}`}>{statusStyles[source.status][0]}</span>
                    {` · ${source.category ?? "Other"} · ${source.collection_method ?? "Not recorded"} · via ${source.provider ?? "unknown"} · ${Math.round(source.confidence * 100)}% confidence · collected ${source.retrieved_at.slice(0, 10)}`}
                    {source.published_at && ` · published ${source.published_at.slice(0, 10)}`}
                  </p>
                  {supports.has(source.reference) && <p className="text-xs text-slate-700">Supports: {supports.get(source.reference)?.join(", ")}</p>}
                  {source.evidence_ids.map((id) => {
                    const record = records.get(id);
                    return record && (
                      <details key={id} className="rounded bg-slate-50 p-2 text-xs text-slate-700">
                        <summary className="cursor-pointer">Evidence record · {record.title}</summary>
                        <p className="mt-2 break-words">{record.summary}</p>
                        {record.excerpt && <blockquote className="mt-1 break-words border-l-2 border-slate-200 pl-2">{record.excerpt}</blockquote>}
                      </details>
                    );
                  })}
                </div>
              </li>
            ))}
            {cards.length === 0 && <li className="py-2 text-slate-600">No evidence source matches these filters.</li>}
          </ul>
        </details>
      )}
    </section>
  );
}
