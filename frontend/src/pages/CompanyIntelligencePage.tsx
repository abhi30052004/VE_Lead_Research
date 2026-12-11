import React, { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, RefreshCw, ThumbsDown, ThumbsUp } from "lucide-react";
import { api } from "../lib/api";
import { TriageBadge } from "../components/TriageBadge";

export const CompanyIntelligencePage: React.FC = () => {
  const { companyId = "" } = useParams();
  const qc = useQueryClient();
  const [selectedJobId, setSelectedJobId] = useState<string | undefined>(undefined);
  const [feedbackMsg, setFeedbackMsg] = useState("");

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["company-intel", companyId, selectedJobId],
    queryFn: () => api.getCompanyIntelligence(companyId, selectedJobId),
    enabled: Boolean(companyId),
  });

  const { data: history = [] } = useQuery({
    queryKey: ["company-history", companyId],
    queryFn: () => api.getCompanyHistory(companyId),
    enabled: Boolean(companyId),
  });

  const reResearchMutation = useMutation({
    mutationFn: () => api.startResearch(companyId, "standard"),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["company-intel", companyId] });
      qc.invalidateQueries({ queryKey: ["company-history", companyId] });
    },
  });

  const feedbackMutation = useMutation({
    mutationFn: (correct: boolean) => {
      if (!data?.job?.id) throw new Error("No research job");
      return api.submitFeedback(data.job.id, { verdict_correct: correct, reason: correct ? "Confirmed by sales" : "Flagged by sales" });
    },
    onSuccess: () => setFeedbackMsg("Feedback recorded for threshold calibration."),
  });

  if (isLoading) return <div className="p-6 text-sm text-slate-500">Loading company intelligence...</div>;
  if (isError) return <div className="rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{(error as Error).message}</div>;
  if (!data) return null;

  const partial = data.job?.partial_results || {};
  const a1 = partial.a1_website || {};
  const a2 = partial.a2_legal || {};
  const a3 = partial.a3_reputation || {};
  const a4 = partial.a4_business || {};
  const a6 = partial.a6_opportunity || {};

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-slate-900">{data.company.name}</h1>
            <TriageBadge
              tier={data.triage?.tier}
              action={data.triage?.action}
              insufficientData={data.triage?.insufficient_data}
              rule={data.triage?.rule_fired}
            />
          </div>
          <p className="mt-1 text-sm text-slate-500">
            Domain: {data.company.domain || "Undiscovered"} · Country: {data.company.country} · Industry:{" "}
            {a4.industry || data.company.industry || "Unknown"}
          </p>
          {data.triage?.rule_fired && (
            <p className="mt-1 text-xs text-slate-500">
              Triage Rule: <code className="rounded bg-slate-100 px-1.5 py-0.5">{data.triage.rule_fired}</code>
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {data.job && (
            <>
              <button
                type="button"
                onClick={() => feedbackMutation.mutate(true)}
                className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-100"
              >
                <ThumbsUp className="h-3.5 w-3.5" /> Verdict Correct
              </button>
              <button
                type="button"
                onClick={() => feedbackMutation.mutate(false)}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100"
              >
                <ThumbsDown className="h-3.5 w-3.5" /> Verdict Wrong
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => reResearchMutation.mutate()}
            disabled={reResearchMutation.isPending}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            {reResearchMutation.isPending ? "Starting..." : "Re-Research"}
          </button>
        </div>
      </div>

      {feedbackMsg && <div className="rounded-lg bg-emerald-50 px-4 py-2 text-xs text-emerald-800">{feedbackMsg}</div>}

      {data.scorecard && (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <h2 className="text-base font-semibold text-slate-900">Deterministic Scorecard (0–100)</h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <ScorePill label="Identity Confidence" value={data.scorecard.identity_confidence} />
            <ScorePill label="Credibility" value={data.scorecard.credibility} />
            <ScorePill label="Risk" value={data.scorecard.risk} invert />
            <ScorePill label="Opportunity" value={data.scorecard.opportunity} />
            <ScorePill label="Coverage" value={data.scorecard.research_coverage} />
          </div>
          <p className="text-xs text-slate-600">{data.scorecard.rationale}</p>
          {data.scorecard.factors.length > 0 && (
            <div className="divide-y divide-slate-100 rounded-lg border border-slate-100">
              {data.scorecard.factors.map((f, idx) => (
                <div key={idx} className="flex items-start justify-between gap-4 px-3 py-2 text-xs">
                  <div>
                    <span className="font-semibold text-slate-800">[{f.score_name}] {f.factor}</span>
                    <div className="text-slate-500">{f.reasoning}</div>
                  </div>
                  <div className="shrink-0 font-mono font-semibold text-slate-700">
                    {f.contribution >= 0 ? `+${f.contribution}` : f.contribution}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* A1 Website Verification */}
        <SectionCard title="Website Verification (A1)">
          <dl className="grid grid-cols-2 gap-2 text-xs">
            <dt className="text-slate-500">Reachable</dt><dd className="font-medium">{String(a1.reachable ?? "Unknown")}</dd>
            <dt className="text-slate-500">DNS / TLS</dt><dd className="font-medium">{String(a1.dns_resolved)} / {String(a1.tls_valid)}</dd>
            <dt className="text-slate-500">Domain Age (days)</dt><dd className="font-medium">{a1.domain_age_days ?? "Unknown"}</dd>
            <dt className="text-slate-500">Pages Crawled</dt><dd className="font-medium">{(a1.pages_crawled || []).length}</dd>
          </dl>
          {(a1.authenticity_flags || []).length > 0 && (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {a1.authenticity_flags.map((flag: string) => (
                <span key={flag} className="rounded bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">{flag}</span>
              ))}
            </div>
          )}
        </SectionCard>

        {/* A2 Legal Verification */}
        <SectionCard title="Legal & Registry Verification (A2)">
          <div className="mb-2 flex items-center gap-2 text-xs">
            <span className={`rounded px-2 py-0.5 font-semibold ${a2.coverage_status === "COVERED" ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-700"}`}>
              {a2.coverage_status || "NOT_COVERED"}
            </span>
            <span className="text-slate-500">Registry: {a2.registry_used || "N/A"}</span>
          </div>
          <p className="text-xs text-slate-700">{a2.match_reasoning || "No registry details recorded."}</p>
          {(data.registry_records || []).map((rr: any) => (
            <div key={rr.id} className="mt-2 rounded bg-slate-50 p-2 text-xs">
              <div><b>Legal Name:</b> {rr.legal_name || "N/A"} · <b>Reg #:</b> {rr.registration_number || "N/A"}</div>
              <div><b>Status:</b> {rr.legal_status || "N/A"} · <b>Address:</b> {rr.registered_address || "N/A"}</div>
              {rr.officers?.length > 0 && (
                <div className="mt-1 text-slate-600">
                  <b>Officers:</b> {rr.officers.map((o: any) => `${o.name} (${o.role || "officer"})`).join(", ")}
                </div>
              )}
            </div>
          ))}
        </SectionCard>

        {/* A3 Online Presence */}
        <SectionCard title="Online Presence & Reputation (A3)">
          <p className="mb-2 text-xs text-slate-600">{a3.public_reviews_summary || "No public summary."}</p>
          {(data.social_profiles || []).length === 0 ? (
            <div className="text-xs text-slate-400">No public social profiles recorded.</div>
          ) : (
            <ul className="space-y-1.5 text-xs">
              {(data.social_profiles || []).map((sp: any, i: number) => (
                <li key={i} className="flex items-center justify-between gap-2 rounded bg-slate-50 px-2.5 py-1.5">
                  <a href={sp.url} target="_blank" rel="noreferrer" className="truncate font-medium text-indigo-600 hover:underline">
                    [{sp.platform}] {sp.url}
                  </a>
                  <span className={`shrink-0 text-[11px] font-semibold ${sp.links_to_official_domain ? "text-emerald-700" : "text-slate-500"}`}>
                    {sp.links_to_official_domain ? "Domain Verified" : "Unverified Link"}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </SectionCard>

        {/* A4 Business Activity & A6 Opportunities */}
        <SectionCard title="Business Activity (A4) & VE Opportunities (A6)">
          <div className="text-xs space-y-1.5">
            <div><b>Business Model:</b> {a4.business_model || "Unknown"}</div>
            <div><b>Services:</b> {(a4.services_and_products || []).join(", ") || "Unknown"}</div>
            <div><b>Size Band:</b> {a6.company_size_band || "Unknown"} · <b>Maturity:</b> {a6.business_maturity || "Unknown"}</div>
            <div><b>Outsourcing Suitability:</b> <span className="font-semibold">{a6.outsourcing_suitability || "UNKNOWN"}</span></div>
          </div>
          {(a6.recommendations || []).length > 0 && (
            <div className="mt-3 space-y-1.5">
              {a6.recommendations.map((rec: any, i: number) => (
                <div key={i} className="rounded bg-indigo-50/60 px-2.5 py-1.5 text-xs">
                  <span className="font-semibold text-indigo-900">{rec.service_area} ({rec.suitability})</span>
                  <div className="text-slate-600">{rec.reasoning}</div>
                </div>
              ))}
            </div>
          )}
        </SectionCard>
      </div>

      {/* Conflicts Panel */}
      <SectionCard title={`Cross-Verification Conflicts (${(data.conflicts || []).length})`}>
        {(data.conflicts || []).length === 0 ? (
          <div className="text-xs text-slate-500">No material cross-source conflicts detected.</div>
        ) : (
          <div className="space-y-2">
            {(data.conflicts || []).map((c) => (
              <div key={c.id} className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                <div>
                  <div className="font-semibold text-amber-900">[{c.severity}] {c.field}</div>
                  <div className="text-amber-800">{c.description}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      {/* Risk Flags */}
      <SectionCard title={`Risk Findings (${(data.risk_flags || []).length})`}>
        <div className="space-y-2">
          {(data.risk_flags || []).map((rf: any) => (
            <div key={rf.id} className="rounded-lg border border-slate-200 p-3 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-900">{rf.title}</span>
                <span className="rounded bg-slate-100 px-2 py-0.5 font-semibold text-slate-700">
                  {rf.severity} · {rf.status}
                </span>
              </div>
              <div className="mt-1 text-slate-600">{rf.description}</div>
            </div>
          ))}
        </div>
      </SectionCard>

      {/* Evidence Explorer */}
      <SectionCard title={`Evidence Records (${(data.evidence || []).length})`}>
        <div className="max-h-96 overflow-y-auto divide-y divide-slate-100">
          {(data.evidence || []).map((ev) => (
            <div key={ev.id} className="py-2.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-slate-900">[{ev.agent}] {ev.title}</span>
                <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium">{ev.verification_status}</span>
              </div>
              <div className="mt-0.5 text-slate-600">{ev.summary}</div>
              <a href={ev.url} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline break-all">
                {ev.url}
              </a>
            </div>
          ))}
        </div>
      </SectionCard>

      {/* Research History */}
      <SectionCard title="Research History">
        {history.length === 0 ? (
          <div className="text-xs text-slate-500">No historical runs found.</div>
        ) : (
          <div className="space-y-2">
            {history.map((h: any) => (
              <div key={h.job_id} className="flex items-center justify-between rounded-lg border border-slate-100 px-3 py-2 text-xs">
                <div>
                  <span className="font-medium">{h.status}</span> · {new Date(h.created_at).toLocaleString()} · Evidence: {h.evidence_count}
                </div>
                <div className="flex items-center gap-3">
                  <TriageBadge tier={h.triage_tier} action={h.triage_action} />
                  <button
                    type="button"
                    onClick={() => setSelectedJobId(h.job_id)}
                    className="font-semibold text-indigo-600 hover:underline"
                  >
                    Load Run
                  </button>
                  <Link to={`/progress/${h.job_id}`} className="text-slate-500 hover:underline">
                    Details
                  </Link>
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
};

const ScorePill: React.FC<{ label: string; value: number; invert?: boolean }> = ({ label, value, invert }) => {
  const highRisk = invert && value >= 65;
  return (
    <div className={`rounded-lg border p-3 ${highRisk ? "border-rose-200 bg-rose-50" : "border-slate-200 bg-slate-50"}`}>
      <div className="text-[11px] font-medium text-slate-500">{label}</div>
      <div className="mt-1 text-xl font-bold text-slate-900">{value}</div>
    </div>
  );
};

const SectionCard: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
    <h2 className="mb-3 text-base font-semibold text-slate-900">{title}</h2>
    {children}
  </div>
);
