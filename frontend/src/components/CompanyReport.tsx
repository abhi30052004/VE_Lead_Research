import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  Briefcase,
  Building2,
  CheckCircle2,
  FileSearch,
  Globe,
  GripVertical,
  Info,
  Landmark,
  Layers,
  Newspaper,
  PanelRightClose,
  PanelRightOpen,
  Scale,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Users,
  type LucideIcon,
} from "lucide-react";
import { type CompanyReportData, type ReportFinding, type ReportSource } from "../lib/api";
import { SourcesEvidence, statusStyles, type SourcesEvidenceHandle } from "./SourcesEvidence";
import { PublicCompanySignals } from "./PublicCompanySignals";
import { TriageBadge } from "./TriageBadge";

const SCORE_CONFIG: {
  key: keyof NonNullable<CompanyReportData["scores"]>;
  label: string;
  icon: LucideIcon;
  barColor: string;
}[] = [
  { key: "risk", label: "Risk", icon: AlertTriangle, barColor: "bg-indigo-600" },
  { key: "identity_confidence", label: "Identity Confidence", icon: Users, barColor: "bg-indigo-600" },
  { key: "credibility", label: "Credibility", icon: ShieldCheck, barColor: "bg-indigo-600" },
  { key: "opportunity", label: "Opportunity", icon: Sparkles, barColor: "bg-indigo-600" },
  { key: "research_coverage", label: "Research Coverage", icon: Layers, barColor: "bg-indigo-600" },
];

type ReportTab = "overview" | "details" | "presence" | "activity" | "risk";

const REPORT_TABS: { id: ReportTab; label: string; icon: LucideIcon }[] = [
  { id: "overview", label: "Overview", icon: Layers },
  { id: "details", label: "Company Details", icon: Building2 },
  { id: "presence", label: "Online Presence", icon: Globe },
  { id: "activity", label: "Business Activity", icon: Briefcase },
  { id: "risk", label: "Risk & Compliance", icon: ShieldAlert },
];

const sectionIconFor = (key: string, title: string): LucideIcon => {
  const k = `${key} ${title}`.toLowerCase();
  if (k.includes("website") || k.includes("domain")) return Globe;
  if (k.includes("registry") || k.includes("incorporation") || k.includes("legal")) return Landmark;
  if (k.includes("presence") || k.includes("social") || k.includes("reputation")) return Users;
  if (k.includes("activity") || k.includes("business") || k.includes("opportunit")) return Briefcase;
  if (k.includes("risk") || k.includes("indicator") || k.includes("compliance")) return ShieldAlert;
  if (k.includes("news") || k.includes("media")) return Newspaper;
  if (k.includes("leadership") || k.includes("people")) return Users;
  if (k.includes("financial")) return BarChart3;
  return FileSearch;
};

const tabForSection = (key: string, title: string): Exclude<ReportTab, "overview"> => {
  const k = `${key} ${title}`.toLowerCase();
  if (k.includes("risk") || k.includes("indicator") || k.includes("compliance") || k.includes("conflict")) return "risk";
  if (k.includes("presence") || k.includes("social") || k.includes("reputation") || k.includes("website") || k.includes("domain")) return "presence";
  if (k.includes("activity") || k.includes("opportunit") || k.includes("news") || k.includes("financial")) return "activity";
  return "details";
};

type Reveal = (reference: string) => void;

function ReferenceButton({ source, label, onReveal }: { source: ReportSource; label?: string; onReveal: Reveal }) {
  return (
    <button
      type="button"
      title={`Show evidence: ${source.title}`}
      onClick={() => onReveal(source.reference)}
      className="break-words text-left text-indigo-700 underline underline-offset-2 hover:text-indigo-900"
    >
      {label || source.reference}
    </button>
  );
}

function Citations({ sources, onReveal }: { sources: ReportSource[]; onReveal: Reveal }) {
  if (!sources.length) return <span className="ml-1.5 text-xs text-slate-600">No source recorded</span>;
  return (
    <span className="ml-1.5 inline-flex flex-wrap gap-2 text-xs">
      {sources.map((source) => (
        <ReferenceButton key={source.reference} source={source} onReveal={onReveal} />
      ))}
    </span>
  );
}

function Findings({
  findings,
  sources,
  onReveal,
}: {
  findings: ReportFinding[];
  sources: Map<string, ReportSource>;
  onReveal: Reveal;
}) {
  if (findings.length === 0) {
    return <p className="text-xs text-slate-500">No findings recorded for this section.</p>;
  }
  return (
    <div className="divide-y divide-slate-100">
      {findings.map((item, idx) => {
        const [status, style] = statusStyles[item.status];
        return (
          <div
            key={`${idx}-${item.label}-${item.status}`}
            className="flex flex-col gap-1.5 py-2 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:justify-between sm:gap-3"
          >
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="text-xs font-semibold text-slate-900">{item.label}</div>
              {item.detail && <p className="break-words text-xs leading-relaxed text-slate-600">{item.detail}</p>}
            </div>
            <div className="flex shrink-0 flex-col items-start gap-1 sm:items-end">
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                <span className={`rounded-md px-2 py-0.5 font-medium ${style}`}>{status}</span>
                {item.severity && <span className="capitalize text-slate-600">{item.severity.toLowerCase()}</span>}
                {item.confidence !== null && (
                  <span className="text-slate-500">{Math.round(item.confidence * 100)}%</span>
                )}
              </div>
              {item.references.length > 0 && (
                <div aria-label="Source references" className="flex flex-wrap gap-1.5 text-[11px]">
                  {item.references.map((ref) => {
                    const source = sources.get(ref);
                    return source && <ReferenceButton key={ref} source={source} onReveal={onReveal} />;
                  })}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function BentoCard({
  title,
  icon: Icon,
  children,
  className = "",
}: {
  title: string;
  icon: LucideIcon;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-2xs ${className}`}>
      <div className="mb-2.5 flex items-center gap-2 border-b border-slate-100 pb-2">
        <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-700">
          <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </div>
        <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
      </div>
      {children}
    </section>
  );
}

const EVIDENCE_WIDTH_KEY = "ve.evidenceSidebarWidth";
const EVIDENCE_COLLAPSED_KEY = "ve.evidenceSidebarCollapsed";
const DEFAULT_EVIDENCE_WIDTH = 420;
const MIN_EVIDENCE_WIDTH = 300;
const MAX_EVIDENCE_WIDTH = 680;

const clampEvidenceWidth = (width: number) =>
  Math.min(MAX_EVIDENCE_WIDTH, Math.max(MIN_EVIDENCE_WIDTH, Math.round(width)));

function readStoredWidth(): number {
  try {
    const raw = window.localStorage.getItem(EVIDENCE_WIDTH_KEY);
    if (!raw) return DEFAULT_EVIDENCE_WIDTH;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? clampEvidenceWidth(parsed) : DEFAULT_EVIDENCE_WIDTH;
  } catch {
    return DEFAULT_EVIDENCE_WIDTH;
  }
}

function readStoredCollapsed(): boolean {
  try {
    return window.localStorage.getItem(EVIDENCE_COLLAPSED_KEY) === "true";
  } catch {
    return false;
  }
}

export function CompanyReport({ report }: { report: CompanyReportData }) {
  const [activeTab, setActiveTab] = useState<ReportTab>("overview");
  const [evidenceWidth, setEvidenceWidth] = useState<number>(readStoredWidth);
  const [isEvidenceCollapsed, setIsEvidenceCollapsed] = useState<boolean>(readStoredCollapsed);
  const [isResizing, setIsResizing] = useState(false);
  const sources = new Map(report.sources.map((source) => [source.reference, source]));
  const evidence = useRef<SourcesEvidenceHandle>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem(EVIDENCE_WIDTH_KEY, String(evidenceWidth));
    } catch {
      // Ignore storage failures in restricted contexts.
    }
  }, [evidenceWidth]);

  useEffect(() => {
    try {
      window.localStorage.setItem(EVIDENCE_COLLAPSED_KEY, String(isEvidenceCollapsed));
    } catch {
      // Ignore storage failures in restricted contexts.
    }
  }, [isEvidenceCollapsed]);

  const reveal: Reveal = (reference) => {
    if (isEvidenceCollapsed) {
      setIsEvidenceCollapsed(false);
      window.requestAnimationFrame(() => evidence.current?.reveal(reference));
      return;
    }
    evidence.current?.reveal(reference);
  };

  const handleResizeStart = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = evidenceWidth;
    setIsResizing(true);

    const onMouseMove = (moveEvent: MouseEvent) => {
      // Dragging the divider right shrinks the sidebar and widens the main report.
      const deltaX = moveEvent.clientX - startX;
      setEvidenceWidth(clampEvidenceWidth(startWidth - deltaX));
    };

    const onMouseUp = () => {
      setIsResizing(false);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUp);
    };

    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUp);
  };

  const handleResizeKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      setEvidenceWidth((w) => clampEvidenceWidth(w + 20));
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      setEvidenceWidth((w) => clampEvidenceWidth(w - 20));
    }
  };

  const cite = (ids: (string | null | undefined)[] = [], type = "") =>
    report.sources.filter(
      (source) => source.source_type.startsWith(type) && source.evidence_ids.some((id) => ids.includes(id))
    );

  const financialIds = report.financial_intelligence?.evidence_ids;
  const filedFigures = cite(financialIds, "financial_sec");
  const filings = [...filedFigures, ...cite(financialIds, "financial_companies_house")];
  const news = report.regulatory_news_intelligence;
  const notices = news?.material_regulatory_actions ?? [];
  const newsItems = (news?.items ?? []).filter(
    (item) => !notices.length || ["FINAL_DECISION", "INVESTIGATION"].includes(item.category)
  );
  const newsSources = [
    ...cite(newsItems.map((item) => item.evidence_id)),
    ...(notices.some((notice) => notice.startsWith("Registry official notice:"))
      ? report.sources.filter((source) => source.source_type.startsWith("registry_"))
      : []),
  ];

  const allSections = useMemo(
    () => [...report.sections, ...(report.intelligence_sections ?? [])],
    [report.sections, report.intelligence_sections]
  );

  const visibleSections = useMemo(
    () =>
      activeTab === "overview"
        ? allSections
        : allSections.filter((s) => tabForSection(s.key, s.title) === activeTab),
    [allSections, activeTab]
  );

  const overview = [report.company.domain, report.company.country, report.company.industry].filter(Boolean).join(" · ");

  const bentoCards = useMemo(() => {
    const items: { key: string; weight: number; node: React.ReactNode }[] = [];
    const findingsWeight = (list: ReportFinding[]) =>
      72 + list.reduce((sum, f) => sum + 42 + Math.ceil((f.detail?.length || 0) * 0.55), 0);

    for (const section of visibleSections) {
      items.push({
        key: section.key,
        weight: findingsWeight(section.findings),
        node: (
          <BentoCard key={section.key} title={section.title} icon={sectionIconFor(section.key, section.title)}>
            <Findings findings={section.findings} sources={sources} onReveal={reveal} />
          </BentoCard>
        ),
      });
    }

    if ((activeTab === "overview" || activeTab === "activity") && report.financial_intelligence) {
      const fi = report.financial_intelligence;
      const metricCount = Object.keys(fi.metrics || {}).length;
      items.push({
        key: "financial_intelligence",
        weight: 110 + metricCount * 32,
        node: (
          <BentoCard key="financial_intelligence" title="Financial Intelligence" icon={BarChart3}>
            <div className="space-y-1.5 text-xs text-slate-700">
              {fi.provider_failure && (
                <p className="rounded-lg bg-amber-50 p-2 text-amber-800">
                  Provider unavailable: {fi.provider_failure}. Disclosure availability is unknown.
                </p>
              )}
              {Object.entries(fi.metrics || {}).map(([name, metric]) => (
                <p key={name}>
                  <span className="font-medium text-slate-900">{name.replace(/_/g, " ")}:</span> {metric.currency}{" "}
                  {metric.value.toLocaleString()} · Period ended {metric.end || "unknown"} · Filed{" "}
                  {metric.filed || "unknown"}
                  <Citations sources={filedFigures} onReveal={reveal} />
                </p>
              ))}
              <p>
                Disclosure:{" "}
                <span className="font-semibold text-slate-900">{fi.disclosure_status || "NOT_AVAILABLE"}</span>
                {(fi.disclosure_status ?? "NOT_AVAILABLE") !== "NOT_AVAILABLE" && (
                  <Citations sources={filings} onReveal={reveal} />
                )}
              </p>
              {fi.business_maturity && (
                <p>
                  Maturity: {fi.business_maturity}
                  <Citations sources={[]} onReveal={reveal} />
                </p>
              )}
              {fi.revenue_display && (
                <p>
                  Reported revenue: {fi.revenue_display}
                  {fi.reporting_period ? ` (${fi.reporting_period})` : ""}
                  <Citations sources={filedFigures} onReveal={reveal} />
                </p>
              )}
              {fi.estimated_company_size_range && (
                <p className="text-slate-600">
                  {fi.estimated_company_size_range}
                  <Citations sources={[]} onReveal={reveal} />
                </p>
              )}
            </div>
          </BentoCard>
        ),
      });
    }

    if ((activeTab === "overview" || activeTab === "activity" || activeTab === "risk") && report.regulatory_news_intelligence) {
      const reg = report.regulatory_news_intelligence;
      items.push({
        key: "regulatory_news_intelligence",
        weight: 100 + (reg.absence_caveat ? 36 : 0),
        node: (
          <BentoCard key="regulatory_news_intelligence" title="News & Regulatory Screening" icon={Newspaper}>
            <div className="space-y-1.5 text-xs text-slate-700">
              <p>
                {(reg.material_regulatory_actions?.length || 0) > 0
                  ? `${reg.material_regulatory_actions?.length} regulatory notice(s) flagged`
                  : `${reg.items?.length ?? 0} news/regulatory item(s) reviewed`}
                {(notices.length > 0 || newsItems.length > 0) && <Citations sources={newsSources} onReveal={reveal} />}
              </p>
              {reg.absence_caveat && <p className="text-slate-600">{reg.absence_caveat}</p>}
            </div>
          </BentoCard>
        ),
      });
    }

    if (activeTab === "overview" || activeTab === "risk") {
      items.push({
        key: "cross_verification",
        weight: findingsWeight(report.verification),
        node: (
          <BentoCard key="cross_verification" title="Cross-verification" icon={ShieldCheck}>
            <Findings findings={report.verification} sources={sources} onReveal={reveal} />
          </BentoCard>
        ),
      });
    }

    if (activeTab === "overview" && report.research_metadata?.provider_failures?.length) {
      const failures = report.research_metadata.provider_failures;
      items.push({
        key: "provider_failures",
        weight: 70 + failures.length * 26,
        node: (
          <BentoCard key="provider_failures" title="Provider failures" icon={AlertTriangle}>
            <ul className="list-disc space-y-1 pl-5 text-xs text-slate-700">
              {failures.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </BentoCard>
        ),
      });
    }

    if (activeTab === "overview" && report.important_sources.length > 0) {
      items.push({
        key: "important_sources",
        weight: 70 + report.important_sources.length * 24,
        node: (
          <BentoCard key="important_sources" title="Important sources" icon={FileSearch}>
            <ul className="space-y-1 text-xs">
              {report.important_sources.map((ref) => {
                const source = sources.get(ref);
                return (
                  source && (
                    <li key={ref}>
                      <ReferenceButton source={source} label={`${ref} — ${source.title}`} onReveal={reveal} />
                    </li>
                  )
                );
              })}
            </ul>
          </BentoCard>
        ),
      });
    }

    const leftCol: React.ReactNode[] = [];
    const rightCol: React.ReactNode[] = [];
    let leftWeight = 0;
    let rightWeight = 0;
    for (const item of items) {
      if (leftWeight <= rightWeight) {
        leftCol.push(item.node);
        leftWeight += item.weight;
      } else {
        rightCol.push(item.node);
        rightWeight += item.weight;
      }
    }
    return { leftCol, rightCol, hasAny: items.length > 0 };
  }, [activeTab, visibleSections, report, sources, filedFigures, filings, notices, newsItems, newsSources]);

  return (
    <article aria-label="Company Intelligence Report" className="min-w-0">
      <div
        className={`flex flex-col gap-5 xl:flex-row xl:items-stretch ${isResizing ? "select-none" : ""}`}
      >
        {/* Left Main Bento Report Column */}
        <div className="min-w-0 flex-1 space-y-4">
          {/* Header & Tab Strip Card */}
          <header className="overflow-hidden rounded-2xl border border-slate-200/90 bg-white shadow-xs">
            <div className="flex flex-wrap items-start justify-between gap-3 p-4 sm:p-5">
              <div className="flex min-w-0 items-start gap-3">
                <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-indigo-100 bg-indigo-50 text-indigo-700">
                  <Building2 className="h-5 w-5" aria-hidden="true" />
                </div>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="break-words text-xl font-bold tracking-tight text-slate-900 sm:text-2xl">
                      {report.company.name}
                    </h2>
                    {report.job.status === "PARTIAL" && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800">
                        <span className="h-1.5 w-1.5 rounded-full bg-amber-500" aria-hidden="true" />
                        Partial research report
                      </span>
                    )}
                    {report.job.status === "COMPLETED" && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-800">
                        <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                        Completed report
                      </span>
                    )}
                    {["QUEUED", "DISPATCHED", "RUNNING", "RETRYING"].includes(report.job.status) && (
                      <span className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-xs font-medium text-indigo-700">
                        Research in progress
                      </span>
                    )}
                  </div>
                  {overview && <p className="mt-1 break-words text-xs text-slate-600">{overview}</p>}
                  {["FAILED", "CANCELLED"].includes(report.job.status) && (
                    <p className="mt-1 text-xs text-rose-700">
                      Research {report.job.status.toLowerCase()}. Available findings are shown below.
                    </p>
                  )}
                </div>
              </div>
            </div>

            {/* Section Navigation Tabs */}
            <nav
              aria-label="Report sections"
              className="flex flex-wrap items-center gap-1 border-t border-slate-100 bg-slate-50/70 px-3 py-2"
            >
              {REPORT_TABS.map((tab) => {
                const TabIcon = tab.icon;
                const active = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setActiveTab(tab.id)}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                      active
                        ? "bg-indigo-600 text-white shadow-2xs"
                        : "text-slate-600 hover:bg-white hover:text-slate-900"
                    }`}
                  >
                    <TabIcon className="h-3.5 w-3.5" aria-hidden="true" />
                    {tab.label}
                  </button>
                );
              })}
            </nav>
          </header>

          {/* Top Summary Row: Executive Summary + Risk Assessment */}
          {(activeTab === "overview" || activeTab === "risk") && (
            <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
              {activeTab === "overview" && (
                <BentoCard title="Executive summary" icon={FileSearch}>
                  <Findings findings={report.executive_summary} sources={sources} onReveal={reveal} />
                </BentoCard>
              )}

              <BentoCard
                title="Risk assessment and recommendation"
                icon={Scale}
                className={activeTab === "risk" ? "lg:col-span-2" : ""}
              >
                <div className="space-y-3">
                  {report.triage ? (
                    <div className="space-y-2">
                      <TriageBadge
                        tier={report.triage.tier}
                        action={report.triage.action}
                        insufficientData={report.triage.insufficient_data}
                      />
                      {report.triage.override_reason && (
                        <p className="text-xs text-slate-700">{report.triage.override_reason}</p>
                      )}
                    </div>
                  ) : (
                    <p className="text-xs text-slate-600">Decision pending.</p>
                  )}

                  {report.research_metadata && (
                    <div className="flex flex-wrap gap-x-3 gap-y-1 rounded-lg bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
                      <span>
                        Execution: <strong className="text-slate-800">{report.research_metadata.completion_status}</strong>
                      </span>
                      <span>
                        Research outcome:{" "}
                        <strong className="text-slate-800">{report.research_metadata.research_outcome || "Not assessed"}</strong>
                      </span>
                      {report.research_metadata.duration_seconds !== null && (
                        <span>{report.research_metadata.duration_seconds}s</span>
                      )}
                      {report.research_metadata.providers_used.length > 0 && (
                        <span>Providers: {report.research_metadata.providers_used.join(", ")}</span>
                      )}
                      <span>
                        Evidence consistency:{" "}
                        <strong className="text-slate-800">
                          {!["COMPLETED", "PARTIAL"].includes(report.research_metadata.completion_status)
                            ? "Not finalized"
                            : report.research_metadata.fact_check_passed
                            ? "Passed"
                            : "Partial"}
                        </strong>
                      </span>
                    </div>
                  )}

                  <p className="flex items-start gap-1.5 text-[11px] leading-relaxed text-slate-500">
                    <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
                    <span>Workflow completion and evidence consistency checks do not establish comprehensive coverage.</span>
                  </p>
                </div>
              </BentoCard>
            </div>
          )}

          {/* 5-Score Metric Strip */}
          {report.scores && activeTab === "overview" && (
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              {SCORE_CONFIG.map(({ key, label, icon: Icon, barColor }) => {
                const value = report.scores?.[key];
                const pct = typeof value === "number" ? Math.max(0, Math.min(100, value)) : 0;
                return (
                  <div
                    key={key}
                    className="rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-2xs"
                  >
                    <dt className="flex items-center gap-1.5 text-[11px] font-medium text-slate-600">
                      <Icon className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
                      <span className="truncate">{label}</span>
                    </dt>
                    <dd className="mt-1.5 text-xl font-bold tabular-nums text-slate-900">
                      {value == null ? (
                        <span className="text-sm font-medium text-slate-500">Unassessed</span>
                      ) : (
                        <>
                          {value} <span className="text-xs font-normal text-slate-500">/ 100</span>
                        </>
                      )}
                    </dd>
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                      <div className={`h-full rounded-full ${barColor}`} style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </dl>
          )}

          {/* Balanced 2-Column Bento Layout so every card auto-sizes and columns stay even */}
          {bentoCards.hasAny && (
            <div className="grid grid-cols-1 items-start gap-3.5 md:grid-cols-2">
              <div className="min-w-0 space-y-3.5">{bentoCards.leftCol}</div>
              <div className="min-w-0 space-y-3.5">{bentoCards.rightCol}</div>
            </div>
          )}

          {/* Collapsible & Secondary Metadata Sections */}
          {report.score_factors.length > 0 && (
            <details className="rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-2xs">
              <summary className="cursor-pointer text-sm font-semibold text-slate-900">Score drivers</summary>
              <div className="mt-3">
                <Findings findings={report.score_factors} sources={sources} onReveal={reveal} />
              </div>
            </details>
          )}

          {!!report.unavailable_sections?.length && (
            <details className="rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-2xs">
              <summary className="cursor-pointer text-sm font-semibold text-slate-900">
                Information not available ({report.unavailable_sections.length})
              </summary>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-slate-700">
                {report.unavailable_sections.map((item) => (
                  <li key={item.key}>
                    <span className="font-medium text-slate-900">{item.title}:</span> {item.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}

          {report.limitations.length > 0 && (
            <details className="rounded-xl border border-slate-200/90 bg-white p-3.5 shadow-2xs">
              <summary className="cursor-pointer text-sm font-semibold text-slate-900">
                Research limitations ({report.limitations.length})
              </summary>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-slate-700">
                {report.limitations.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </details>
          )}

          <PublicCompanySignals report={report} onReveal={reveal} />
          <p className="text-xs text-slate-500">{report.disclaimer}</p>
        </div>

        {/* Resizable Vertical Divider (Desktop) */}
        {!isEvidenceCollapsed && (
          <div
            role="separator"
            tabIndex={0}
            aria-orientation="vertical"
            aria-label="Resize Research Sources & Evidence sidebar"
            aria-valuemin={MIN_EVIDENCE_WIDTH}
            aria-valuemax={MAX_EVIDENCE_WIDTH}
            aria-valuenow={evidenceWidth}
            onMouseDown={handleResizeStart}
            onKeyDown={handleResizeKeyDown}
            title="Drag to resize panels"
            className="group relative hidden w-3 -mx-2.5 shrink-0 cursor-col-resize items-center justify-center focus-visible:outline-2 focus-visible:outline-indigo-500 xl:flex"
          >
            <div
              className={`h-full w-0.5 rounded-full transition-colors ${
                isResizing ? "bg-indigo-500" : "bg-slate-200 group-hover:bg-indigo-400"
              }`}
            />
            <div className="absolute flex h-8 w-4 items-center justify-center rounded-md border border-slate-200 bg-white text-slate-400 shadow-2xs transition group-hover:border-indigo-300 group-hover:text-indigo-600">
              <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
            </div>
          </div>
        )}

        {/* Right Sticky Sidebar: Research Sources & Evidence */}
        <aside
          aria-label="Research Sources & Evidence sidebar"
          style={
            !isEvidenceCollapsed
              ? ({ "--evidence-width": `${evidenceWidth}px` } as React.CSSProperties)
              : undefined
          }
          className={`min-w-0 shrink-0 self-start xl:sticky xl:top-4 ${
            isEvidenceCollapsed ? "w-full xl:w-11" : "w-full xl:w-[var(--evidence-width)]"
          }`}
        >
          {isEvidenceCollapsed ? (
            <div className="flex items-center justify-between rounded-2xl border border-slate-200/90 bg-white px-3 py-2.5 shadow-xs xl:flex-col xl:justify-start xl:gap-3 xl:px-1.5 xl:py-3">
              <button
                type="button"
                onClick={() => setIsEvidenceCollapsed(false)}
                aria-label="Expand Research Sources & Evidence"
                title="Expand Research Sources & Evidence"
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-700 transition hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700"
              >
                <PanelRightOpen className="h-4 w-4" aria-hidden="true" />
              </button>
              <span className="text-xs font-semibold text-slate-600 xl:rotate-180 xl:[writing-mode:vertical-rl]">
                Sources &amp; Evidence
              </span>
            </div>
          ) : (
            <div className="mb-2 flex justify-end">
              <button
                type="button"
                onClick={() => setIsEvidenceCollapsed(true)}
                aria-label="Collapse Research Sources & Evidence"
                title="Collapse Research Sources & Evidence"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 shadow-2xs transition hover:border-indigo-200 hover:bg-indigo-50 hover:text-indigo-700"
              >
                <PanelRightClose className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Collapse</span>
              </button>
            </div>
          )}

          <div className={isEvidenceCollapsed ? "hidden" : ""}>
            <SourcesEvidence ref={evidence} report={report} />
          </div>
        </aside>
      </div>
    </article>
  );
}
