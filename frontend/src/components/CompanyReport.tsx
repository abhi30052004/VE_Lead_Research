import { useRef } from "react";
import { type CompanyReportData, type ReportFinding, type ReportSource } from "../lib/api";
import { SourcesEvidence, statusStyles, type SourcesEvidenceHandle } from "./SourcesEvidence";
import { PublicCompanySignals } from "./PublicCompanySignals";
import { TriageBadge } from "./TriageBadge";

const scoreLabels = {
  risk: "Risk",
  identity_confidence: "Identity confidence",
  credibility: "Credibility",
  opportunity: "Opportunity",
  research_coverage: "Research coverage",
} as const;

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
      {sources.map((source) => <ReferenceButton key={source.reference} source={source} onReveal={onReveal} />)}
    </span>
  );
}

function Findings({ findings, sources, onReveal }: { findings: ReportFinding[]; sources: Map<string, ReportSource>; onReveal: Reveal }) {
  return (
    <table className="block w-full text-left text-sm sm:table sm:table-fixed">
      <thead className="sr-only sm:not-sr-only sm:table-header-group">
        <tr className="bg-slate-50 text-xs text-slate-600">
          <th scope="col" className="w-[72%] px-3 py-2 font-medium">Finding</th>
          <th scope="col" className="px-3 py-2 font-medium">Assessment</th>
        </tr>
      </thead>
      <tbody className="block divide-y divide-slate-100 sm:table-row-group">
        {findings.map((item, idx) => {
          const [status, style] = statusStyles[item.status];
          return (
            <tr key={`${idx}-${item.label}-${item.status}`} className="block px-2 py-2 sm:table-row">
              <td className="block min-w-0 break-words sm:table-cell sm:px-3 sm:py-2 sm:align-top">
                <span className="font-medium text-slate-900">{item.label}</span>
                <p className="text-slate-700">{item.detail}</p>
              </td>
              <td className="mt-1.5 block min-w-0 sm:mt-0 sm:table-cell sm:px-3 sm:py-2 sm:align-top">
                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  <span className={`rounded px-1.5 py-0.5 font-medium ${style}`}>{status}</span>
                  {item.severity && <span className="capitalize text-slate-600">{item.severity.toLowerCase()}</span>}
                  {item.confidence !== null && <span className="text-slate-600">{Math.round(item.confidence * 100)}% confidence</span>}
                </div>
                {item.references.length > 0 && (
                  <div aria-label="Source references" className="mt-1 flex flex-wrap gap-2 text-xs">
                    {item.references.map((ref) => {
                      const source = sources.get(ref);
                      return source && <ReferenceButton key={ref} source={source} onReveal={onReveal} />;
                    })}
                  </div>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function CompanyReport({ report }: { report: CompanyReportData }) {
  const sources = new Map(report.sources.map((source) => [source.reference, source]));
  const evidence = useRef<SourcesEvidenceHandle>(null);
  const reveal: Reveal = (reference) => evidence.current?.reveal(reference);
  const cite = (ids: (string | null | undefined)[] = [], type = "") =>
    report.sources.filter((source) => source.source_type.startsWith(type) && source.evidence_ids.some((id) => ids.includes(id)));
  const financialIds = report.financial_intelligence?.evidence_ids;
  const filedFigures = cite(financialIds, "financial_sec");
  const filings = [...filedFigures, ...cite(financialIds, "financial_companies_house")];
  const news = report.regulatory_news_intelligence;
  const notices = news?.material_regulatory_actions ?? [];
  const newsItems = (news?.items ?? []).filter((item) => !notices.length || ["FINAL_DECISION", "INVESTIGATION"].includes(item.category));
  const newsSources = [
    ...cite(newsItems.map((item) => item.evidence_id)),
    ...(notices.some((notice) => notice.startsWith("Registry official notice:")) ? report.sources.filter((source) => source.source_type.startsWith("registry_")) : []),
  ];
  const overview = [report.company.domain, report.company.country, report.company.industry].filter(Boolean).join(" · ");
  return (
    <article aria-label="Company Intelligence Report" className="min-w-0 space-y-6 rounded-xl border border-slate-200 bg-white p-4 sm:p-6">
      <header className="space-y-1">
        <h2 className="break-words text-2xl font-semibold tracking-tight text-slate-900">{report.company.name}</h2>
        {overview && <p className="break-words text-sm text-slate-600">{overview}</p>}
        {report.job.status === "PARTIAL" && <p className="text-sm font-medium text-amber-800">Partial research report</p>}
        {["QUEUED", "DISPATCHED", "RUNNING", "RETRYING"].includes(report.job.status) && <p className="text-sm text-slate-600">Research in progress</p>}
        {["FAILED", "CANCELLED"].includes(report.job.status) && (
          <p className="text-sm text-slate-600">Research {report.job.status.toLowerCase()}. Available findings are shown below.</p>
        )}
      </header>

      <section>
        <h3 className="mb-2 text-base font-semibold text-slate-900">Executive summary</h3>
        <Findings findings={report.executive_summary} sources={sources} onReveal={reveal} />
      </section>

      <section>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-base font-semibold text-slate-900">Risk assessment and recommendation</h3>
          {report.research_metadata && (
            <span className="text-xs text-slate-500">
              Execution: {report.research_metadata.completion_status}
              {` · Research outcome:${report.research_metadata.research_outcome || "Not assessed"}`}
              {report.research_metadata.duration_seconds !== null ? ` · ${report.research_metadata.duration_seconds}s` : ""}
              {report.research_metadata.providers_used.length > 0 ? ` · Providers: ${report.research_metadata.providers_used.join(", ")}` : ""}
              {` · Evidence consistency: ${!["COMPLETED", "PARTIAL"].includes(report.research_metadata.completion_status) ? "Not finalized" : report.research_metadata.fact_check_passed ? "Passed" : "Partial"}`}
            </span>
          )}
        </div>
        <p className="mb-2 text-xs text-slate-500">Workflow completion and evidence consistency checks do not establish comprehensive coverage.</p>
        {report.triage ? (
          <div className="space-y-2">
            <TriageBadge tier={report.triage.tier} action={report.triage.action} insufficientData={report.triage.insufficient_data} />
            {report.triage.override_reason && <p className="text-sm text-slate-700">{report.triage.override_reason}</p>}
          </div>
        ) : <p className="text-sm text-slate-600">Decision pending.</p>}
        {report.scores && (
          <dl className="my-3 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {(Object.keys(scoreLabels) as (keyof typeof scoreLabels)[]).map((key) => (
              <div key={key} className="rounded-lg bg-slate-50 p-3">
                <dt className="text-xs text-slate-600">{scoreLabels[key]}</dt>
                <dd className="text-xl font-semibold tabular-nums text-slate-900">{report.scores?.[key] == null ? "Unassessed" : <>{report.scores[key]} <span className="text-xs font-normal text-slate-500">/ 100</span></>}</dd>
              </div>
            ))}
          </dl>
        )}
      </section>

      {[...report.sections, ...(report.intelligence_sections ?? [])].map((section) => (
        <section key={section.key}>
          <h3 className="mb-2 text-base font-semibold text-slate-900">{section.title}</h3>
          <Findings findings={section.findings} sources={sources} onReveal={reveal} />
        </section>
      ))}

      {(report.financial_intelligence || report.regulatory_news_intelligence) && (
        <section className="grid gap-4 sm:grid-cols-2">
          {report.financial_intelligence && (
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-sm">
              <h3 className="mb-1.5 font-semibold text-slate-900">Financial Intelligence</h3>
              {report.financial_intelligence.provider_failure && <p className="text-sm text-amber-800">Provider unavailable: {report.financial_intelligence.provider_failure}. Disclosure availability is unknown.</p>}
              {Object.entries(report.financial_intelligence.metrics || {}).map(([name, metric]) => (
                <p key={name} className="text-sm text-slate-700">{name.replace(/_/g, " ")}: {metric.currency} {metric.value.toLocaleString()} ? Period ended {metric.end || "unknown"} ? Filed {metric.filed || "unknown"}<Citations sources={filedFigures} onReveal={reveal} /></p>
              ))}
              <p className="text-slate-700">
                Disclosure: <span className="font-medium">{report.financial_intelligence.disclosure_status || "NOT_AVAILABLE"}</span>
                {(report.financial_intelligence.disclosure_status ?? "NOT_AVAILABLE") !== "NOT_AVAILABLE" && <Citations sources={filings} onReveal={reveal} />}
              </p>
              {report.financial_intelligence.business_maturity && (
                <p className="text-slate-700">Maturity: {report.financial_intelligence.business_maturity}<Citations sources={[]} onReveal={reveal} /></p>
              )}
              {report.financial_intelligence.revenue_display && (
                <p className="text-slate-700">
                  Reported revenue: {report.financial_intelligence.revenue_display}
                  {report.financial_intelligence.reporting_period ? ` (${report.financial_intelligence.reporting_period})` : ""}
                  <Citations sources={filedFigures} onReveal={reveal} />
                </p>
              )}
              {report.financial_intelligence.estimated_company_size_range && (
                <p className="text-xs text-slate-600">{report.financial_intelligence.estimated_company_size_range}<Citations sources={[]} onReveal={reveal} /></p>
              )}
            </div>
          )}
          {report.regulatory_news_intelligence && (
            <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-sm">
              <h3 className="mb-1.5 font-semibold text-slate-900">News &amp; Regulatory Screening</h3>
              <p className="text-slate-700">
                {(report.regulatory_news_intelligence.material_regulatory_actions?.length || 0) > 0
                  ? `${report.regulatory_news_intelligence.material_regulatory_actions?.length} regulatory notice(s) flagged`
                  : `${report.regulatory_news_intelligence.items?.length ?? 0} news/regulatory item(s) reviewed`}
                {(notices.length > 0 || newsItems.length > 0) && <Citations sources={newsSources} onReveal={reveal} />}
              </p>
              {report.regulatory_news_intelligence.absence_caveat && (
                <p className="text-xs text-slate-600">{report.regulatory_news_intelligence.absence_caveat}</p>
              )}
            </div>
          )}
        </section>
      )}

      <section>
        <h3 className="mb-2 text-base font-semibold text-slate-900">Cross-verification</h3>
        <Findings findings={report.verification} sources={sources} onReveal={reveal} />
      </section>
      {report.score_factors.length > 0 && (
        <details className="rounded-lg border border-slate-200 p-3">
          <summary className="cursor-pointer font-medium text-slate-900">Score drivers</summary>
          <div className="mt-2"><Findings findings={report.score_factors} sources={sources} onReveal={reveal} /></div>
        </details>
      )}
      {!!report.research_metadata?.provider_failures?.length && (
        <section aria-label="Provider failures">
          <h3 className="font-semibold text-slate-900">Provider failures</h3>
          <ul className="list-disc pl-5 text-sm text-slate-700">{report.research_metadata.provider_failures.map((reason) => <li key={reason}>{reason}</li>)}</ul>
        </section>
      )}
      {!!report.unavailable_sections?.length && (
        <section>
          <h3 className="mb-2 text-base font-semibold text-slate-900">Information not available</h3>
          <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">
            {report.unavailable_sections.map((item) => <li key={item.key}><span className="font-medium">{item.title}:</span> {item.reason}</li>)}
          </ul>
        </section>
      )}
      {report.limitations.length > 0 && (
        <section>
          <h3 className="mb-2 text-base font-semibold text-slate-900">Research limitations</h3>
          <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">
            {report.limitations.map((item) => <li key={item}>{item}</li>)}
          </ul>
        </section>
      )}
      {report.important_sources.length > 0 && (
        <section>
          <h3 className="mb-2 text-base font-semibold text-slate-900">Important sources</h3>
          <ul className="space-y-1 text-sm">
            {report.important_sources.map((ref) => {
              const source = sources.get(ref);
              return source && <li key={ref}><ReferenceButton source={source} label={`${ref} — ${source.title}`} onReveal={reveal} /></li>;
            })}
          </ul>
        </section>
      )}
      <SourcesEvidence ref={evidence} report={report} />
      <PublicCompanySignals report={report} onReveal={reveal} />
      <p className="text-xs text-slate-500">{report.disclaimer}</p>
    </article>
  );
}
