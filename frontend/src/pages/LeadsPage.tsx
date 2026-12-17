import React, { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  History,
  Plus,
  Upload,
} from "lucide-react";
import { api, CsvImportResult, LeadCreateInput, LeadItem } from "../lib/api";
import { LEADS_PAGE_SIZE, leadGroup, leadsQuery } from "../lib/leadsQuery";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import { MaterialSelect } from "../components/MaterialSelect";

const COUNTRY_OPTIONS: { value: string; label: string }[] = [
  { value: "WORLDWIDE", label: "Worldwide / Global" },
  { value: "US", label: "United States (US)" },
  { value: "GB", label: "United Kingdom (GB)" },
  { value: "IN", label: "India (IN)" },
  { value: "AR", label: "Argentina (AR)" },
  { value: "AU", label: "Australia (AU)" },
  { value: "AT", label: "Austria (AT)" },
  { value: "BD", label: "Bangladesh (BD)" },
  { value: "BE", label: "Belgium (BE)" },
  { value: "BR", label: "Brazil (BR)" },
  { value: "CA", label: "Canada (CA)" },
  { value: "CL", label: "Chile (CL)" },
  { value: "CN", label: "China (CN)" },
  { value: "CO", label: "Colombia (CO)" },
  { value: "CZ", label: "Czechia (CZ)" },
  { value: "DK", label: "Denmark (DK)" },
  { value: "EG", label: "Egypt (EG)" },
  { value: "EE", label: "Estonia (EE)" },
  { value: "FI", label: "Finland (FI)" },
  { value: "FR", label: "France (FR)" },
  { value: "DE", label: "Germany (DE)" },
  { value: "GH", label: "Ghana (GH)" },
  { value: "GR", label: "Greece (GR)" },
  { value: "HK", label: "Hong Kong (HK)" },
  { value: "HU", label: "Hungary (HU)" },
  { value: "ID", label: "Indonesia (ID)" },
  { value: "IE", label: "Ireland (IE)" },
  { value: "IL", label: "Israel (IL)" },
  { value: "IT", label: "Italy (IT)" },
  { value: "JP", label: "Japan (JP)" },
  { value: "KE", label: "Kenya (KE)" },
  { value: "KR", label: "South Korea (KR)" },
  { value: "LU", label: "Luxembourg (LU)" },
  { value: "MY", label: "Malaysia (MY)" },
  { value: "MX", label: "Mexico (MX)" },
  { value: "MA", label: "Morocco (MA)" },
  { value: "NL", label: "Netherlands (NL)" },
  { value: "NZ", label: "New Zealand (NZ)" },
  { value: "NG", label: "Nigeria (NG)" },
  { value: "NO", label: "Norway (NO)" },
  { value: "PK", label: "Pakistan (PK)" },
  { value: "PE", label: "Peru (PE)" },
  { value: "PH", label: "Philippines (PH)" },
  { value: "PL", label: "Poland (PL)" },
  { value: "PT", label: "Portugal (PT)" },
  { value: "QA", label: "Qatar (QA)" },
  { value: "RO", label: "Romania (RO)" },
  { value: "SA", label: "Saudi Arabia (SA)" },
  { value: "SG", label: "Singapore (SG)" },
  { value: "ZA", label: "South Africa (ZA)" },
  { value: "ES", label: "Spain (ES)" },
  { value: "LK", label: "Sri Lanka (LK)" },
  { value: "SE", label: "Sweden (SE)" },
  { value: "CH", label: "Switzerland (CH)" },
  { value: "TW", label: "Taiwan (TW)" },
  { value: "TH", label: "Thailand (TH)" },
  { value: "TR", label: "Turkey (TR)" },
  { value: "UA", label: "Ukraine (UA)" },
  { value: "AE", label: "United Arab Emirates (AE)" },
  { value: "VN", label: "Vietnam (VN)" },
];

const INDUSTRY_OPTIONS: string[] = [
  "Software / SaaS",
  "AI & Machine Learning",
  "Data Engineering & Analytics",
  "IT Services & Consulting",
  "Cybersecurity",
  "FinTech & Financial Services",
  "Healthcare & Life Sciences",
  "E-Commerce & Retail",
  "Manufacturing & Logistics",
  "Telecommunications",
  "Media & Marketing",
  "Education & EdTech",
  "Real Estate & PropTech",
  "Energy & Utilities",
  "Professional Services",
  "Government & Public Sector",
  "Non-Profit",
  "Other",
];

const LAST_LEAD_JOB_KEY = "ve_last_research_job_id";

function readLastLeadJobId(): string | null {
  try {
    return window.localStorage.getItem(LAST_LEAD_JOB_KEY) || null;
  } catch {
    return null;
  }
}

function writeLastLeadJobId(jobId: string | null) {
  try {
    if (jobId) {
      window.localStorage.setItem(LAST_LEAD_JOB_KEY, jobId);
    } else {
      window.localStorage.removeItem(LAST_LEAD_JOB_KEY);
    }
  } catch {
    // Ignore storage errors in restricted environments.
  }
}

/** Add leads and follow the ones in progress. Leads whose research has ended are on LeadHistoryPage. */
export const LeadsPage: React.FC = () => {
  const navigate = useNavigate();
  const { jobId: routeJobId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialJobId = routeJobId || searchParams.get("job_id") || readLastLeadJobId();

  const qc = useQueryClient();
  const [shownJobId, setShownJobId] = useState<string | null>(initialJobId);
  const [showAddForm, setShowAddForm] = useState(false);
  const [createdLead, setCreatedLead] = useState<LeadItem | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const scrollToPanel = useRef(false);
  const [csvResult, setCsvResult] = useState<CsvImportResult | null>(null);
  const [form, setForm] = useState<LeadCreateInput>({
    company_name: "",
    website: "",
    business_email: "",
    country: "",
    industry: "",
    notes: "",
    depth: "standard",
  });

  const createMutation = useMutation({
    mutationFn: (payload: LeadCreateInput) => api.createLead(payload),
    onMutate: () => setCreatedLead(null),
    onSuccess: (lead) => {
      setCreatedLead(lead);
      if (lead.latest_job_id) {
        writeLastLeadJobId(lead.latest_job_id);
        setShownJobId(lead.latest_job_id);
      }
      qc.setQueryData(leadsQuery(leadGroup(lead)).queryKey, (prev) => {
        if (!prev) return undefined; // not loaded yet; a list of one would look complete
        const filtered = prev.filter((item) => item.id !== lead.id);
        return [lead, ...filtered].slice(0, LEADS_PAGE_SIZE);
      });
      void qc.invalidateQueries({ queryKey: ["leads"], refetchType: "active" });
      void qc.invalidateQueries({ queryKey: ["dashboard-stats"], refetchType: "active" });
      setShowAddForm(false);
      setForm({ company_name: "", website: "", business_email: "", country: "", industry: "", notes: "", depth: "standard" });
    },
  });

  useEffect(() => {
    const paramJob = routeJobId || searchParams.get("job_id");
    if (paramJob) {
      writeLastLeadJobId(paramJob);
      setShownJobId(paramJob);
    }
  }, [routeJobId, searchParams]);

  // The report opens above the list, so bring it into view when a row further down opens it.
  useEffect(() => {
    if (scrollToPanel.current) panelRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    scrollToPanel.current = false;
  }, [shownJobId]);

  const importMutation = useMutation({
    mutationFn: (file: File) => api.importLeadsCsv(file),
    onSuccess: (res) => {
      setCsvResult(res);
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    createMutation.mutate({
      ...form,
      country: form.country || undefined,
      business_email: form.business_email?.trim() || undefined,
      website: form.website?.trim() || undefined,
      industry: form.industry?.trim() || undefined,
      notes: form.notes?.trim() || undefined,
    });
  };

  const handleCsvChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      importMutation.mutate(file);
      e.target.value = "";
    }
  };

  const showEmptyState = !shownJobId && !showAddForm && !createMutation.isPending;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Leads & Research</h1>
          <p className="text-sm text-slate-500">Add a lead or import a CSV, then follow the research live.</p>
        </div>
        {!showEmptyState && (
          <div className="flex items-center gap-2.5">
            <label className="relative inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 focus-within:ring-2 focus-within:ring-indigo-500">
              <Upload className="h-4 w-4" />
              <span>{importMutation.isPending ? "Importing..." : "Import CSV"}</span>
              <input aria-label="Import CSV" type="file" accept=".csv" disabled={importMutation.isPending} onChange={handleCsvChange} className="absolute inset-0 w-full cursor-pointer opacity-0" data-testid="csv-upload-input" />
            </label>
            <button
              type="button"
              disabled={createMutation.isPending}
              onClick={() => setShowAddForm((v) => !v)}
              aria-expanded={showAddForm && !createMutation.isPending}
              aria-controls="lead-intake-form"
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700"
            >
              <Plus className="h-4 w-4" />
              Add Lead
            </button>
          </div>
        )}
      </div>

      {createdLead && (
        <div
          role="status"
          className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4 text-sm ${createdLead.deduplicated ? "border-amber-200 bg-amber-50 text-amber-900" : "border-emerald-200 bg-emerald-50 text-emerald-900"
            }`}
        >
          <div className="flex items-center gap-2">
            {createdLead.deduplicated ? (
              <AlertTriangle className="h-4 w-4 shrink-0 text-amber-700" />
            ) : (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-700" />
            )}
            {createdLead.deduplicated ? (
              <span>
                <b>{createdLead.company_name}</b> ({createdLead.country}) already exists — no new research was started. Latest job status:{" "}
                <b>{createdLead.latest_job_status || createdLead.status}</b>. Open it to view or retry.
              </span>
            ) : (
              <span>
                Lead <b>{createdLead.company_name}</b> accepted — research job status: <b>{createdLead.latest_job_status || createdLead.status}</b>.
              </span>
            )}
          </div>
          <div className="flex items-center gap-3 text-xs font-semibold">
            {createdLead.latest_job_id && (
              <button
                type="button"
                onClick={() => setShownJobId(createdLead.latest_job_id || null)}
                className="text-indigo-700 hover:underline"
              >
                {createdLead.deduplicated ? "Open existing job" : "View Progress"}
              </button>
            )}
            <Link
              to={`/companies/${createdLead.company_id}${createdLead.latest_job_id ? `?job_id=${createdLead.latest_job_id}` : ""}`}
              className="text-emerald-800 hover:underline"
            >
              Company Intelligence
            </Link>
          </div>
        </div>
      )}

      {csvResult && (
        <div className="space-y-2 rounded-xl border border-indigo-200 bg-indigo-50 p-4 text-sm text-indigo-900">
          <div>
            CSV Import complete: <b>{csvResult.created_count}</b> created, <b>{csvResult.deduplicated_count}</b> deduplicated,{" "}
            <b>{csvResult.failed_count}</b> failed (out of {csvResult.total_rows} rows).
          </div>
          {csvResult.errors.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-xs text-rose-800">
              {csvResult.errors.slice(0, 10).map((errItem) => (
                <li key={`${errItem.row}-${errItem.error}`}>
                  Row {errItem.row}: {errItem.error}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {importMutation.isError && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
          CSV Import error: {(importMutation.error as Error).message}
        </div>
      )}

      {showAddForm && !createMutation.isPending && (
        <form id="lead-intake-form" onSubmit={handleSubmit} className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <h2 className="text-base font-semibold text-slate-900">New Lead Intake</h2>
          {createMutation.isError && (
            <div className="rounded-lg bg-rose-50 p-3 text-xs text-rose-700">
              {(createMutation.error as Error).message}
            </div>
          )}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div>
              <label htmlFor="lead-company-name" className="mb-1 block text-xs font-medium text-slate-700">Company Name *</label>
              <input
                id="lead-company-name"
                autoFocus
                required
                value={form.company_name}
                onChange={(e) => setForm({ ...form, company_name: e.target.value })}
                placeholder="Acme Systems Ltd"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="lead-business-email" className="mb-1 block text-xs font-medium text-slate-700">
                Business Email <span className="font-normal text-slate-500">(optional)</span>
              </label>
              <input
                id="lead-business-email"
                type="email"
                value={form.business_email || ""}
                onChange={(e) => setForm({ ...form, business_email: e.target.value })}
                placeholder="founder@acmesystems.com"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="lead-country" className="mb-1 block text-xs font-medium text-slate-700">
                Country <span className="font-normal text-slate-500">(optional, improves matching)</span>
              </label>
              <MaterialSelect
                id="lead-country"
                aria-label="Country"
                value={form.country || ""}
                onChange={(val) => setForm({ ...form, country: val })}
                options={[{ value: "", label: "Not known" }, ...COUNTRY_OPTIONS]}
                className="w-full"
              />
            </div>
            <div>
              <label htmlFor="lead-website" className="mb-1 block text-xs font-medium text-slate-700">Website (optional — auto-discovered if blank)</label>
              <input
                id="lead-website"
                value={form.website || ""}
                onChange={(e) => setForm({ ...form, website: e.target.value })}
                placeholder="https://acmesystems.com"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="lead-industry" className="mb-1 block text-xs font-medium text-slate-700">Industry</label>
              <MaterialSelect
                id="lead-industry"
                aria-label="Industry"
                value={form.industry || ""}
                onChange={(val) => setForm({ ...form, industry: val })}
                options={[
                  { value: "", label: "Select industry (optional)" },
                  ...INDUSTRY_OPTIONS.map((ind) => ({ value: ind, label: ind })),
                ]}
                className="w-full"
              />
            </div>
            <div>
              <label htmlFor="lead-depth" className="mb-1 block text-xs font-medium text-slate-700">Research Depth</label>
              <MaterialSelect
                id="lead-depth"
                aria-label="Research Depth"
                value={form.depth || "standard"}
                onChange={(val) => setForm({ ...form, depth: val as LeadCreateInput["depth"] })}
                options={[
                  { value: "quick", label: "Quick" },
                  { value: "standard", label: "Standard" },
                  { value: "deep", label: "Deep" },
                ]}
                className="w-full"
              />
            </div>
          </div>
          <div>
            <label htmlFor="lead-notes" className="mb-1 block text-xs font-medium text-slate-700">Notes (kept internal, never sent to external LLMs)</label>
            <textarea
              id="lead-notes"
              rows={2}
              value={form.notes || ""}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowAddForm(false)}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              Create & Start Research
            </button>
          </div>
        </form>
      )}

      {(createMutation.isPending || shownJobId) && (
        <div ref={panelRef} className="scroll-mt-4 rounded-xl border border-indigo-200 bg-slate-50/70 p-5 shadow-xs">
          <ResearchProgressPanel
            jobId={createMutation.isPending ? null : shownJobId}
            starting={
              createMutation.variables && (createMutation.isPending || shownJobId === createdLead?.latest_job_id)
                ? createMutation.variables
                : undefined
            }
            onNotFound={() => {
              writeLastLeadJobId(null);
              setShownJobId(null);
              if (routeJobId) {
                navigate("/leads", { replace: true });
              } else if (searchParams.has("job_id")) {
                const next = new URLSearchParams(searchParams);
                next.delete("job_id");
                setSearchParams(next, { replace: true });
              }
            }}
          />
        </div>
      )}

      {showEmptyState && (
        <div className="relative overflow-hidden rounded-2xl border border-slate-200/90 bg-white px-6 py-14 text-center shadow-xs">
          {/* Subtle corner pastel waves */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -left-24 -top-24 h-64 w-64 rounded-full bg-indigo-100/50 blur-2xl"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-24 -right-24 h-64 w-64 rounded-full bg-violet-100/50 blur-2xl"
          />

          <div className="relative z-10 mx-auto flex max-w-md flex-col items-center">
            {/* Folder + Document + Magnifying Glass Illustration */}
            <svg viewBox="0 0 120 96" className="mb-4 h-24 w-28" aria-hidden="true">
              <ellipse cx="56" cy="84" rx="38" ry="6" fill="#eef2ff" />
              <rect x="34" y="14" width="40" height="48" rx="6" fill="#f8fafc" stroke="#cbd5e1" strokeWidth="1.5" />
              <line x1="42" y1="24" x2="66" y2="24" stroke="#cbd5e1" strokeWidth="2.5" strokeLinecap="round" />
              <line x1="42" y1="32" x2="62" y2="32" stroke="#e2e8f0" strokeWidth="2.5" strokeLinecap="round" />
              <line x1="42" y1="40" x2="58" y2="40" stroke="#e2e8f0" strokeWidth="2.5" strokeLinecap="round" />
              <path
                d="M22 34 C22 30.7 24.7 28 28 28 H44 L49 34 H78 C81.3 34 84 36.7 84 40 V74 C84 77.3 81.3 80 78 80 H28 C24.7 80 22 77.3 22 74 Z"
                fill="url(#folderGrad)"
              />
              <circle cx="76" cy="52" r="15" fill="#ffffff" fillOpacity="0.88" stroke="#6366f1" strokeWidth="3" />
              <line x1="87" y1="63" x2="96" y2="72" stroke="#6366f1" strokeWidth="4" strokeLinecap="round" />
              <line x1="94" y1="22" x2="99" y2="17" stroke="#4f46e5" strokeWidth="2" strokeLinecap="round" />
              <line x1="99" y1="28" x2="105" y2="26" stroke="#4f46e5" strokeWidth="2" strokeLinecap="round" />
              <line x1="89" y1="19" x2="91" y2="13" stroke="#4f46e5" strokeWidth="2" strokeLinecap="round" />
              <defs>
                <linearGradient id="folderGrad" x1="22" y1="28" x2="84" y2="80" gradientUnits="userSpaceOnUse">
                  <stop stopColor="#c7d2fe" />
                  <stop offset="1" stopColor="#a5b4fc" />
                </linearGradient>
              </defs>
            </svg>

            <h2 className="text-lg font-semibold text-slate-900">Research a new company</h2>
            <p className="mt-1.5 text-sm text-slate-500">Add a lead and its progress and report will appear here.</p>

            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                onClick={() => setShowAddForm(true)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition hover:bg-indigo-700"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
                <span>Add Lead</span>
              </button>

              <label className="relative inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 shadow-2xs transition hover:bg-slate-50">
                <Upload className="h-4 w-4" aria-hidden="true" />
                <span>{importMutation.isPending ? "Importing..." : "Import CSV"}</span>
                <input
                  aria-label="Import CSV"
                  type="file"
                  accept=".csv"
                  disabled={importMutation.isPending}
                  onChange={handleCsvChange}
                  data-testid="csv-upload-input"
                  className="absolute inset-0 w-full cursor-pointer opacity-0"
                />
              </label>
            </div>

            <div className="my-5 flex w-48 items-center gap-3 text-xs text-slate-400">
              <span className="h-px flex-1 bg-slate-200" />
              <span>or</span>
              <span className="h-px flex-1 bg-slate-200" />
            </div>

            <Link
              to="/history"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-indigo-700 shadow-2xs transition hover:border-indigo-200 hover:bg-indigo-50/50"
            >
              <History className="h-4 w-4" aria-hidden="true" />
              <span>View history</span>
            </Link>
          </div>
        </div>
      )}
    </div>
  );
};
