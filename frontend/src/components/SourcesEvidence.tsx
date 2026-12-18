import { useImperativeHandle, useRef, useState, type Ref, type SyntheticEvent } from "react";
import { flushSync } from "react-dom";
import {
  BookOpen, Briefcase, ChevronDown, FileText, Globe, History, Landmark, Newspaper, Search, ShieldCheck, Star, Users, type LucideIcon,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { api, type CompanyReportData, type ReportFinding, type ReportSource, type SourceActivity, type EvidenceItem } from "../lib/api";
import { InlineLoader } from "./InlineLoader";
import { MaterialSelect } from "./MaterialSelect";
import { Dialog } from "./Dialog";
import { CountUp } from "./reactbits/CountUp";

export const statusStyles: Record<ReportFinding["status"], [string, string]> = {
  VERIFIED: ["Verified", "bg-emerald-50 text-emerald-800"],
  PARTIALLY_VERIFIED: ["Partially verified", "bg-sky-50 text-sky-800"],
  CONFLICTING: ["Conflicting", "bg-rose-50 text-rose-800"],
  INFERRED: ["Inferred", "bg-violet-50 text-violet-800"],
  UNKNOWN: ["Unknown", "bg-slate-100 text-slate-700"],
};

const activityStyles: Record<SourceActivity["status"], [string, string]> = {
  SUCCESS: ["Success", "text-emerald-700"],
  PARTIAL: ["Success", "text-emerald-700"],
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
  instagram: "https://www.instagram.com", linkedin: "https://www.linkedin.com", facebook: "https://www.facebook.com",
  x: "https://x.com", twitter: "https://x.com", youtube: "https://www.youtube.com", github: "https://github.com",
};
const filters = [
  ["all", "All"], ["success", "Success"], ["restricted", "Restricted"],
  ["failed", "Failed"], ["not_found", "Nothing found"], ["link_only", "Link only"],
] as const;
type Group = Exclude<(typeof filters)[number][0], "all">;
const groups: Partial<Record<SourceActivity["status"], Group>> = {
  SUCCESS: "success", PARTIAL: "success", RESTRICTED: "restricted", NOT_FOUND: "not_found", LINK_ONLY: "link_only",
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

function BrandSvgIcon({ brand }: { brand: string }) {
  if (brand === "instagram") {
    return (
      <svg aria-hidden viewBox="0 0 24 24" className="size-5 shrink-0 rounded" fill="none">
        <defs>
          <linearGradient id="ig-grad" x1="0%" y1="100%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#f58529" />
            <stop offset="50%" stopColor="#dd2a7b" />
            <stop offset="100%" stopColor="#515bd4" />
          </linearGradient>
        </defs>
        <rect x="2" y="2" width="20" height="20" rx="5.5" fill="url(#ig-grad)" />
        <rect x="6.5" y="6.5" width="11" height="11" rx="3.2" stroke="#fff" strokeWidth="1.8" />
        <circle cx="12" cy="12" r="2.7" stroke="#fff" strokeWidth="1.8" />
        <circle cx="15.8" cy="8.2" r="1" fill="#fff" />
      </svg>
    );
  }
  if (brand === "linkedin") {
    return (
      <svg aria-hidden viewBox="0 0 24 24" className="size-5 shrink-0 rounded">
        <rect x="2" y="2" width="20" height="20" rx="4" fill="#0A66C2" />
        <path fill="#fff" d="M7.5 9.8h2.2v7.2H7.5V9.8zm1.1-3.5a1.3 1.3 0 1 1 0 2.6 1.3 1.3 0 0 1 0-2.6zm3.1 3.5h2.1v1h.03c.3-.56 1.02-1.15 2.1-1.15 2.25 0 2.67 1.48 2.67 3.4V17h-2.2v-3.48c0-.83-.02-1.9-1.16-1.9-1.16 0-1.34.9-1.34 1.84V17h-2.2V9.8z" />
      </svg>
    );
  }
  if (brand === "facebook") {
    return (
      <svg aria-hidden viewBox="0 0 24 24" className="size-5 shrink-0 rounded">
        <rect x="2" y="2" width="20" height="20" rx="4" fill="#1877F2" />
        <path fill="#fff" d="M15.1 12.8l.4-2.6h-2.5V8.5c0-.7.35-1.4 1.46-1.4h1.13V4.9s-1.02-.17-2-.17c-2.05 0-3.39 1.24-3.39 3.49v1.98H8v2.6h2.2V19h2.8v-6.2h2.1z" />
      </svg>
    );
  }
  if (brand === "x" || brand === "twitter") {
    return (
      <svg aria-hidden viewBox="0 0 24 24" className="size-5 shrink-0 rounded">
        <rect x="2" y="2" width="20" height="20" rx="4" fill="#0F172A" />
        <path fill="#fff" d="M16.9 6.5h2l-4.4 5 5.2 6.8h-4l-3.2-4.1-3.6 4.1h-2l4.7-5.4-4.9-6.4h4.1l2.9 3.8 3.2-3.8zm-.7 10.6h1.1L9.6 7.6H8.4l7.8 9.5z" />
      </svg>
    );
  }
  if (brand === "youtube") {
    return (
      <svg aria-hidden viewBox="0 0 24 24" className="size-5 shrink-0 rounded">
        <rect x="2" y="4.5" width="20" height="15" rx="4" fill="#FF0000" />
        <path fill="#fff" d="M10 9.2l5.5 2.8L10 14.8V9.2z" />
      </svg>
    );
  }
  return null;
}

function detectBrand(url?: string, sourceKey?: string): string | null {
  const k = (sourceKey || "").toLowerCase();
  if (k === "instagram" || k === "linkedin" || k === "facebook" || k === "x" || k === "twitter" || k === "youtube") return k;
  if (!url) return null;
  try {
    const host = new URL(url).hostname.toLowerCase().replace(/^www\./, "");
    if (host === "instagram.com" || host.endsWith(".instagram.com")) return "instagram";
    if (host === "linkedin.com" || host.endsWith(".linkedin.com")) return "linkedin";
    if (host === "facebook.com" || host.endsWith(".facebook.com")) return "facebook";
    if (host === "x.com" || host === "twitter.com" || host.endsWith(".x.com") || host.endsWith(".twitter.com")) return "x";
    if (host === "youtube.com" || host.endsWith(".youtube.com") || host === "youtu.be") return "youtube";
  } catch {
    return null;
  }
  return null;
}

function SourceIcon({ url, category, sourceKey }: { url?: string; category: string; sourceKey?: string }) {
  const [failedUrl, setFailedUrl] = useState("");
  const brand = detectBrand(url, sourceKey);
  if (brand) return <BrandSvgIcon brand={brand} />;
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
  const [filter, setFilter] = useState<(typeof filters)[number][0]>(
    (report.source_activity ?? []).length > 0 ? "success" : "all",
  );
  const [category, setCategory] = useState("");
  const [search, setSearch] = useState("");
  const [opened, setOpened] = useState(false);
  const [selected, setSelected] = useState<{ source: string; reason?: string | null; sources: ReportSource[]; profiles?: SourceActivity["profiles"] } | null>(null);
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
      entry.scrollIntoView({ behavior: "smooth", block: "center" });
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
    .filter((row) => row.attempts > 0 || row.references?.length || row.profiles?.length || row.discovery_status)
    .map((row) => ({ ...row, sources: (row.references ?? []).flatMap((ref) => byReference.get(ref) ?? []) }));
  const unused = activity.filter((row) => !(row.attempts > 0 || row.references?.length || row.profiles?.length || row.discovery_status));
  const other = report.sources.filter((source) => !linked.has(source.reference));
  const attempted = checked.filter((row) => row.attempts > 0).length;
  const count = (group: Group) => checked.filter((row) => row.attempts > 0 && groupOf(row.status) === group).length;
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
      {evidence.isLoading && <InlineLoader label="Loading evidence records..." />}
      {evidence.error && <p role="alert" className="text-xs text-rose-700">{evidence.error.message}</p>}
      <ul className="divide-y divide-slate-100 text-sm">
        {items.map((source) => <SourceDetails key={source.reference} source={source} supports={supports.get(source.reference)} records={records} active={active === source.reference} />)}
      </ul>
    </>
  );
  const showDetails = (row: NonNullable<typeof selected>) => {
    setOpened(true);
    setSelected(row);
  };

  return (
    <section ref={container} aria-labelledby="sources-evidence-heading" className="max-h-[calc(100vh-5rem)] overflow-y-auto rounded-2xl border border-slate-200 bg-white p-3 sm:p-4">
      <div className="flex items-center gap-2.5">
        <ShieldCheck aria-hidden className="size-5 shrink-0 text-emerald-700" />
        <div className="min-w-0">
          <h3 id="sources-evidence-heading" className="text-base font-semibold text-slate-900">Research Sources &amp; Evidence</h3>
          <p className="break-words text-sm text-slate-600">{report.company.name} research report</p>
        </div>
      </div>

      {checked.length > 0 ? (
        <>
          <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            {([
              ["Sources attempted", attempted, "text-slate-900"],
              ["Successful", count("success"), "text-emerald-700"],
              ["Restricted", count("restricted"), "text-rose-700"],
              ["Failed", count("failed"), "text-rose-700"],
              ["Nothing found", count("not_found"), "text-slate-900"],
            ] as const).map(([label, value, colour]) => (
              <div key={label} className="flex flex-col justify-between">
                <dt className="text-sm text-slate-600">{label}</dt>
                <dd className={`mt-1 text-xl font-semibold tabular-nums ${value ? colour : "text-slate-500"}`}>
                  <CountUp to={value} duration={0.4} />
                </dd>
              </div>
            ))}
          </dl>
          <div aria-hidden className="mt-3 flex h-1.5 overflow-hidden rounded-full bg-slate-100">
            <div className="bg-emerald-600" style={{ width: share("success") }} />
          </div>
          {report.source_summary && <p className="mt-2 text-xs text-slate-600">{report.source_summary.verified_evidence} verified evidence sources</p>}
        </>
      ) : (
        <p className="mt-3 text-sm text-slate-600">Source attempts were not recorded for this run.</p>
      )}

      <div className="mt-3 space-y-2">
        {checked.length > 0 && (
          <div role="group" aria-label="Filter by result" className="flex flex-nowrap items-center gap-0.5 overflow-x-auto">
            {filters.map(([key, label]) => (
              <button
                key={key}
                type="button"
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
                className={`shrink-0 whitespace-nowrap rounded-full px-2 py-1 text-[11px] transition ${filter === key ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-600 hover:bg-slate-50"}`}
              >
                {label}
              </button>
            ))}
          </div>
        )}
        <div className="grid grid-cols-2 gap-2">
          <MaterialSelect
            aria-label="Category"
            value={category}
            onChange={setCategory}
            options={[
              { value: "", label: "All categories" },
              ...categories.map((name) => ({ value: name, label: name })),
            ]}
            className="w-full min-w-0"
          />
          <input
            type="search"
            aria-label="Search sources"
            placeholder="Search sources"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            className={`${fieldClass} w-full min-w-0`}
          />
        </div>
      </div>

      {!activity.some(row => row.category === "Social profile") && activity.some(row => row.category === "Web search" && ["FAILED", "RESTRICTED", "QUOTA_EXCEEDED", "DISABLED", "NOT_CONFIGURED"].includes(row.status)) && (
        <p role="status" className="mt-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
          Social profiles could not be discovered because public search was unavailable and no usable profile links were retained from the website. Check the search provider details below. This does not mean the company has no social accounts.
        </p>
      )}

      <ul aria-label="Sources checked" className="mt-3 space-y-2">
        {rows.map((row) => (
          <li key={`${row.category}-${row.source}`}>
            <details className="group rounded-xl border border-slate-200" onToggle={onToggle}>
              <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl px-3 py-2.5 hover:bg-slate-50 [&::-webkit-details-marker]:hidden">
                <SourceIcon url={(row.key && iconSites[row.key]) || row.sources[0]?.url} category={row.category} sourceKey={row.key} />
                <span className="min-w-0 flex-1">
                  <span className="block break-words text-sm font-semibold text-slate-900">{row.source}</span>
                  <span className="block text-xs text-slate-600">{row.method || row.category}</span>
                </span>
                <span className={`shrink-0 text-xs font-medium ${activityStyles[row.status][1]}`}>{row.method === "Platform discovery" && row.discovery_status ? ({ FOUND: "Found", NOT_FOUND: "No matching profile", SEARCH_FAILED: "Search failed", BUDGET_SKIPPED: "Budget skipped", RESTRICTED: "Access restricted" }[row.discovery_status] || row.discovery_status) : row.category === "Company registry" && row.status === "NOT_FOUND" ? "No verified company match" : activityStyles[row.status][0]}</span>
                <button type="button" aria-label={`Details for ${row.source}`} className="rounded-lg border border-slate-300 px-2 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-50"
                  onClick={(event) => { event.preventDefault(); event.stopPropagation(); showDetails(row); }}>Details</button>
                <ChevronDown aria-hidden className="size-4 shrink-0 text-slate-500 transition-transform group-open:rotate-180" />
              </summary>
              <div className="space-y-2 border-t border-slate-100 px-3 py-2.5">
                <p className="text-xs text-slate-600">
                  {row.category}
                  {row.attempts > 0 && ` · ${row.succeeded} of ${row.attempts} ${row.category === "Social profile" ? "direct page " : ""}request${row.attempts === 1 ? "" : "s"} succeeded`}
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
              <div className="space-y-3 border-t border-slate-100 px-3 py-2.5">
                {otherRows.map(source => <div key={source.reference}>
                  <button type="button" onClick={() => showDetails({ source: source.title, sources: [source] })} className="rounded-lg border border-slate-300 px-2 py-1 text-xs text-indigo-700">Details for {source.title}</button>
                  {evidenceList([source])}
                </div>)}
              </div>
            </details>
          </li>
        )}
        {rows.length + otherRows.length === 0 && <li className="px-1 py-2 text-sm text-slate-600">No source matches these filters.</li>}
      </ul>

      {unused.length > 0 && (
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer text-slate-700">Not used in this run ({unused.length})</summary>
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {unused.map((row) => <li key={`${row.category}-${row.source}`}><span className="font-medium text-slate-800">{row.source}:</span> {row.reason} <button type="button" className="text-indigo-700 underline" onClick={() => showDetails({ ...row, sources: [] })}>Details for {row.source}</button></li>)}
          </ul>
        </details>
      )}
      <p className="mt-3 text-xs text-slate-600">Links open the exact company profile, article or record used as evidence. Pages that were only linked to are not counted as attempted.</p>
      {selected && <Dialog titleId="source-details-title" wide onClose={() => setSelected(null)}>
        <div className="flex items-start justify-between gap-4">
          <h2 id="source-details-title" className="text-lg font-semibold">{selected.source} — Collected details</h2>
          <button type="button" onClick={() => setSelected(null)} className="rounded-lg border px-3 py-1.5 text-sm">Close</button>
        </div>
        {selected.reason && <p className="mt-3 text-sm text-slate-600">{selected.reason}</p>}
        {selected.profiles?.map(profile => <div key={profile.url} className="mt-4 space-y-3">
          {isWebUrl(profile.url) && <a href={profile.url} target="_blank" rel="noreferrer" className="break-all text-sm text-indigo-700 underline">{profile.url}</a>}
          {profile.sections.map(section => <section key={section.section} className="rounded-xl border border-slate-200 p-3">
            <h3 className="font-semibold">{{ about: "About", contacts: "Business contacts and lead excerpts", posts: "Recent posts found" }[section.section] || section.section}</h3>
            <p className="mt-1 text-xs text-slate-600">{section.status.replaceAll("_", " ")} · Direct access: {section.direct_status.replaceAll("_", " ")}</p>
            {section.reason && <p className="mt-1 text-sm text-slate-600">{section.reason}</p>}
            {profile.collected.filter(item => item.section === section.section).map(item => <div key={item.evidence_id} className="mt-3 border-t border-slate-100 pt-3">
              <p className="whitespace-pre-wrap break-words text-sm">{item.text}</p>
              <p className="mt-2 text-xs text-slate-600">{item.method} · Collected {utcTime(item.retrieved_at)}{item.published_at ? ` · Published ${item.published_at}` : section.section === "posts" ? " · Publication date unavailable" : ""}</p>
              {isWebUrl(item.url) && <a href={item.url} target="_blank" rel="noreferrer" className="break-all text-xs text-indigo-700 underline">View source</a>}
            </div>)}
            {!profile.collected.some(item => item.section === section.section) && <p className="mt-2 text-sm text-slate-600">No details collected for this section.</p>}
          </section>)}
        </div>)}
        <div className="mt-4 space-y-3">
          {evidence.isLoading && <InlineLoader label="Loading collected details..." />}
          {evidence.error && <p role="alert" className="text-sm text-rose-700">Could not load full evidence records. <button type="button" className="underline" onClick={() => evidence.refetch()}>Retry</button></p>}
          {selected.sources.map(source => <article key={source.reference} className="rounded-xl border border-slate-200 p-3">
            <SourceLink source={source} label={source.title} />
            <p className="mt-1 text-xs text-slate-600">{source.collection_method} · via {source.provider} · Collected {utcTime(source.retrieved_at)}</p>
            {source.evidence_ids.map(id => {
              const record = records.get(id);
              return record ? <div key={id} className="mt-2 text-sm"><p>{record.summary}</p>{record.excerpt && <blockquote className="mt-2 whitespace-pre-wrap break-words border-l-2 pl-3">{record.excerpt}</blockquote>}</div> : null;
            })}
            {!source.evidence_ids.some(id => records.has(id)) && <p className="mt-2 whitespace-pre-wrap break-words text-sm">{source.excerpt || "Only the source reference was recorded."}</p>}
          </article>)}
          {!selected.sources.length && !selected.profiles?.some(profile => profile.collected.length) && <p className="text-sm text-slate-600">No details were collected from this source in this run.</p>}
        </div>
      </Dialog>}
    </section>
  );
}
