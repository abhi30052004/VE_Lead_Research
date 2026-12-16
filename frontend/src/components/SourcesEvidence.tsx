import { useImperativeHandle, useRef, useState, type Ref, type SyntheticEvent } from "react";
import { flushSync } from "react-dom";
import {
  BookOpen, Briefcase, ChevronDown, FileText, Globe, History, Landmark, Newspaper, Search, ShieldCheck, Star, Users, type LucideIcon,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { api, type CompanyReportData, type ReportFinding, type ReportSource, type SourceActivity, type EvidenceItem } from "../lib/api";
import { PageLoader } from "./PageLoader";

export const statusStyles: Record<ReportFinding["status"], [string, string]> = {
  VERIFIED: ["Verified", "bg-emerald-50 text-emerald-800"],
  PARTIALLY_VERIFIED: ["Partially verified", "bg-sky-50 text-sky-800"],
  CONFLICTING: ["Conflicting", "bg-rose-50 text-rose-800"],
  INFERRED: ["Inferred", "bg-violet-50 text-violet-800"],
  UNKNOWN: ["Unknown", "bg-slate-100 text-slate-700"],
};

const activityStyles: Record<SourceActivity["status"], [string, string]> = {
  SUCCESS: ["Success", "text-emerald-700"],
  PARTIAL: ["Partial", "text-amber-800"],
  RESTRICTED: ["Restricted", "text-rose-700"],
  NOT_FOUND: ["Nothing found", "text-slate-600"],
  NOT_CONFIGURED: ["Not configured", "text-slate-600"],
  DISABLED: ["Switched off", "text-slate-600"],
  QUOTA_EXCEEDED: ["Limit reached", "text-rose-700"],
  FAILED: ["Failed", "text-rose-700"],
  LINK_ONLY: ["Link found, not opened", "text-slate-600"],
};

const categoryIcons: Record<string, LucideIcon> = {
  Website: Globe, "Web search": Search, News: Newspaper, "Company registry": Landmark, "Financial filings": FileText,
  "Domain records": ShieldCheck, "Website history": History, "Public knowledge base": BookOpen, "Job board": Briefcase,
  "Social profile": Users, Reputation: Star,
};
// Shown when a source found nothing, or when its evidence address has no icon.
const iconSites: Record<string, string> = {
  gleif: "https://www.gleif.org", gdelt: "https://www.gdeltproject.org", wikidata: "https://www.wikidata.org",
  wikipedia: "https://en.wikipedia.org", tavily: "https://tavily.com", duckduckgo: "https://duckduckgo.com",
};
const filters = [
  ["all", "All"], ["success", "Success"], ["partial", "Partial"], ["restricted", "Restricted"],
  ["failed", "Failed"], ["not_found", "Nothing found"], ["link_only", "Link only"],
] as const;
type Group = Exclude<(typeof filters)[number][0], "all">;
const groups: Partial<Record<SourceActivity["status"], Group>> = {
  SUCCESS: "success", PARTIAL: "partial", RESTRICTED: "restricted", NOT_FOUND: "not_found", LINK_ONLY: "link_only",
};
const groupOf = (status: SourceActivity["status"]): Group => groups[status] ?? "failed";

const utcTime = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
};

export interface SourcesEvidenceHandle {
  reveal: (reference: string) => void;
}

const isWebUrl = (url: string) => /^https?:\/\//i.test(url);
const fieldClass = "rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-900";

function SourceLink({ source, label }: { source: ReportSource; label?: string }) {
  if (source.direct_link === false || !isWebUrl(source.url)) return <span>{label || source.reference}</span>;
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

function SourceIcon({ url, category }: { url?: string; category: string }) {
  const [failedUrl, setFailedUrl] = useState("");
  const Fallback = categoryIcons[category] ?? Globe;
  let httpsOrigin = "";
  if (url) {
    try {
      const parsed = new URL(url);
      if (parsed.protocol === "https:") httpsOrigin = parsed.origin;
    } catch {
      httpsOrigin = "";
    }
  }
  if (!httpsOrigin || failedUrl === url) return <Fallback aria-hidden className="size-5 shrink-0 text-slate-500" />;
  // Loaded only over HTTPS from the source itself to prevent mixed content and third-party tracking.
  return (
    <img
      src={`${httpsOrigin}/favicon.ico`}
      alt=""
      width={20}
      height={20}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailedUrl(url || "")}
      className="size-5 shrink-0 rounded"
    />
  );
}

function SourceDetails({ source, supports, records, active }: { source: ReportSource; supports?: string[]; records: Map<string, EvidenceItem>; active: boolean }) {
  return (
    <li
      data-reference={source.reference}
      tabIndex={-1}
      className={`min-w-0 scroll-mt-20 space-y-1 rounded px-2 py-2 ${active ? "bg-indigo-50 ring-2 ring-indigo-300" : ""}`}
    >
      <SourceLink source={source} label={`${source.reference} — ${source.title}`} />
      {source.direct_link === false
        ? <p className="text-xs text-slate-600">No direct record link{source.record_id && ` · Record ${source.record_id}`}</p>
        : <p className="break-all text-xs text-slate-600">{source.url}</p>}
      <p className="text-xs text-slate-600">
        <span className={`rounded px-1.5 py-0.5 font-medium ${statusStyles[source.status][1]}`}>{statusStyles[source.status][0]}</span>
        {` · ${source.collection_method ?? "Not recorded"} · via ${source.provider ?? "unknown"} · ${Math.round(source.confidence * 100)}% confidence · collected ${utcTime(source.retrieved_at)}`}
        {source.published_at && ` · published ${source.published_at.slice(0, 10)}`}
      </p>
      {supports && <p className="text-xs text-slate-700">Supports: {supports.join(", ")}</p>}
      {source.evidence_ids.map((id) => {
        const record = records.get(id);
        return record && (
          <details key={id} open={active} className="rounded bg-slate-50 p-2 text-xs text-slate-700">
            <summary className="cursor-pointer">Evidence record · {record.title}</summary>
            <p className="mt-2 break-words">{record.summary}</p>
            {record.excerpt && <blockquote className="mt-1 break-words border-l-2 border-slate-200 pl-2">{record.excerpt}</blockquote>}
          </details>
        );
      })}
    </li>
  );
}

export function SourcesEvidence({ report, ref }: { report: CompanyReportData; ref?: Ref<SourcesEvidenceHandle> }) {
  const container = useRef<HTMLElement>(null);
  const [active, setActive] = useState("");
  const [filter, setFilter] = useState<(typeof filters)[number][0]>("all");
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [opened, setOpened] = useState(false);
  const evidence = useQuery({
    queryKey: ["job-evidence", report.job.id],
    queryFn: () => api.getJobEvidence(report.job.id),
    enabled: opened && report.sources.length > 0,
  });
  useImperativeHandle(ref, () => ({
    reveal(reference) {
      // The card may be hidden by a filter, so show every card before looking for it.
      flushSync(() => {
        setFilter("all");
        setCategory("");
        setSearch("");
        setOpened(true);
        setActive(reference);
      });
      const entry = container.current?.querySelector<HTMLElement>(`[data-reference="${CSS.escape(reference)}"]`);
      const card = entry?.closest("details");
      if (!entry || !card) return;
      card.open = true;
      entry.scrollIntoView({ block: "center" });
      entry.focus({ preventScroll: true });
    },
  }), []);
  const activity = report.source_activity ?? [];
  if (!report.sources.length && !activity.length) return null;

  const records = new Map(evidence.data?.map((record) => [record.id, record]));
  const byReference = new Map(report.sources.map((source) => [source.reference, source]));
  const supports = new Map<string, string[]>();
  const sections = [...report.sections, ...(report.intelligence_sections ?? [])];
  for (const finding of [...report.verification, ...sections.flatMap((section) => section.findings)]) {
    for (const ref of finding.references) {
      const labels = supports.get(ref) ?? [];
      if (!labels.includes(finding.label)) supports.set(ref, [...labels, finding.label]);
    }
  }

  const linked = new Set(activity.flatMap((row) => row.references ?? []));
  const checked = activity
    .filter((row) => row.attempts > 0 || row.references?.length)
    .map((row) => ({ ...row, sources: (row.references ?? []).flatMap((ref) => byReference.get(ref) ?? []) }));
  const unused = activity.filter((row) => !(row.attempts > 0 || row.references?.length));
  const other = report.sources.filter((source) => !linked.has(source.reference));
  const attempted = checked.filter((row) => row.status !== "LINK_ONLY").length;
  const count = (group: Group) => checked.filter((row) => groupOf(row.status) === group).length;
  const share = (group: Group) => `${attempted ? (count(group) / attempted) * 100 : 0}%`;

  const text = search.trim().toLowerCase();
  const matches = (source: ReportSource) => `${source.title} ${source.url} ${source.provider ?? ""}`.toLowerCase().includes(text);
  const rows = checked.filter(
    (row) =>
      (filter === "all" || groupOf(row.status) === filter) &&
      (!category || row.category === category) &&
      (!text || row.source.toLowerCase().includes(text) || row.sources.some(matches)),
  );
  const otherRows = filter === "all" ? other.filter((source) => (!category || (source.category ?? "Other") === category) && (!text || matches(source))) : [];
  const categories = [...new Set([...checked.map((row) => row.category), ...other.map((source) => source.category ?? "Other")])].sort();
  const onToggle = (event: SyntheticEvent<HTMLDetailsElement>) => event.currentTarget.open && setOpened(true);
  const evidenceList = (items: ReportSource[]) => (
    <>
      {evidence.isLoading && <PageLoader inline label="Loading evidence records..." />}
      {evidence.error && <p role="alert" className="text-xs text-rose-700">{evidence.error.message}</p>}
      <ul className="divide-y divide-slate-100 text-sm">
        {items.map((source) => <SourceDetails key={source.reference} source={source} supports={supports.get(source.reference)} records={records} active={active === source.reference} />)}
      </ul>
    </>
  );

  return (
    <section ref={container} aria-labelledby="sources-evidence-heading" className="rounded-2xl border border-slate-200 bg-white p-3 sm:p-4">
      <div className="flex items-center gap-2.5">
        <ShieldCheck aria-hidden className="size-5 shrink-0 text-emerald-700" />
        <div className="min-w-0">
          <h3 id="sources-evidence-heading" className="text-base font-semibold text-slate-900">Research Sources &amp; Evidence</h3>
          <p className="break-words text-sm text-slate-600">{report.company.name} research report</p>
        </div>
      </div>

      {checked.length > 0 ? (
        <>
          <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            {([
              ["Sources attempted", attempted, "text-slate-900"],
              ["Successful", count("success"), "text-emerald-700"],
              ["Partial", count("partial"), "text-amber-800"],
              ["Restricted", count("restricted"), "text-rose-700"],
              ["Failed", count("failed"), "text-rose-700"],
              ["Nothing found", count("not_found"), "text-slate-900"],
            ] as const).map(([label, value, colour]) => (
              <div key={label} className="flex flex-col justify-between">
                <dt className="text-sm text-slate-600">{label}</dt>
                <dd className={`mt-1 text-xl font-semibold tabular-nums ${value ? colour : "text-slate-500"}`}>{value}</dd>
              </div>
            ))}
          </dl>
          <div aria-hidden className="mt-3 flex h-1.5 overflow-hidden rounded-full bg-slate-100">
            <div className="bg-emerald-600" style={{ width: share("success") }} />
            <div className="bg-amber-400" style={{ width: share("partial") }} />
          </div>
          {report.source_summary && <p className="mt-2 text-xs text-slate-600">{report.source_summary.verified_evidence} verified evidence sources</p>}
        </>
      ) : (
        <p className="mt-3 text-sm text-slate-600">Source attempts were not recorded for this run.</p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {checked.length > 0 && (
          <div role="group" aria-label="Filter by result" className="flex flex-wrap gap-1">
            {filters.map(([key, label]) => (
              <button
                key={key}
                type="button"
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
                className={`rounded-full px-3 py-1.5 text-sm ${filter === key ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-600 hover:bg-slate-50"}`}
              >
                {label}
              </button>
            ))}
          </div>
        )}
        <div className="flex flex-wrap gap-2 sm:ml-auto">
          <select aria-label="Category" value={category} onChange={(event) => setCategory(event.target.value)} className={fieldClass}>
            <option value="">All categories</option>
            {categories.map((name) => <option key={name}>{name}</option>)}
          </select>
          <input type="search" aria-label="Search sources" placeholder="Search sources" value={search} onChange={(event) => setSearch(event.target.value)} className={`${fieldClass} w-40`} />
        </div>
      </div>

      <ul aria-label="Sources checked" className="mt-3 space-y-2">
        {rows.map((row) => (
          <li key={`${row.category}-${row.source}`}>
            <details className="group rounded-xl border border-slate-200" onToggle={onToggle}>
              <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl px-3 py-2.5 hover:bg-slate-50 [&::-webkit-details-marker]:hidden">
                <SourceIcon url={(row.key && iconSites[row.key]) || row.sources[0]?.url} category={row.category} />
                <span className="min-w-0 flex-1">
                  <span className="block break-words text-sm font-semibold text-slate-900">{row.source}</span>
                  <span className="block text-xs text-slate-600">{row.method || row.category}</span>
                </span>
                <span className={`shrink-0 text-xs font-medium ${activityStyles[row.status][1]}`}>{activityStyles[row.status][0]}</span>
                <ChevronDown aria-hidden className="size-4 shrink-0 text-slate-500 transition-transform group-open:rotate-180" />
              </summary>
              <div className="space-y-2 border-t border-slate-100 px-3 py-2.5">
                <p className="text-xs text-slate-600">
                  {row.category}
                  {row.attempts > 0 && ` · ${row.succeeded} of ${row.attempts} request${row.attempts === 1 ? "" : "s"} succeeded`}
                  {row.from_cache > 0 && ` · ${row.from_cache} from cache`}
                </p>
                {row.reason && <p className="text-sm text-slate-700">{row.reason}</p>}
                {row.sources.length > 0 ? evidenceList(row.sources) : <p className="text-sm text-slate-600">No evidence in this report comes from this source.</p>}
              </div>
            </details>
          </li>
        ))}
        {otherRows.length > 0 && (
          <li>
            <details className="group rounded-xl border border-slate-200" onToggle={onToggle}>
              <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl px-3 py-2.5 hover:bg-slate-50 [&::-webkit-details-marker]:hidden">
                <FileText aria-hidden className="size-5 shrink-0 text-slate-500" />
                <span className="flex-1 text-sm font-semibold text-slate-900">{checked.length ? "Other evidence" : "Evidence sources"} ({otherRows.length})</span>
                <ChevronDown aria-hidden className="size-4 shrink-0 text-slate-500 transition-transform group-open:rotate-180" />
              </summary>
              <div className="border-t border-slate-100 px-3 py-2.5">{evidenceList(otherRows)}</div>
            </details>
          </li>
        )}
        {rows.length + otherRows.length === 0 && <li className="px-1 py-2 text-sm text-slate-600">No source matches these filters.</li>}
      </ul>

      {unused.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-slate-700">Not used in this run ({unused.length})</summary>
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {unused.map((row) => <li key={`${row.category}-${row.source}`}><span className="font-medium text-slate-800">{row.source}:</span> {row.reason}</li>)}
          </ul>
        </details>
      )}
      <p className="mt-3 text-xs text-slate-600">Links open the exact company profile, article or record used as evidence. Pages that were only linked to are not counted as attempted.</p>
    </section>
  );
}
