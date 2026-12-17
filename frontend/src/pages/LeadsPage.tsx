import React, { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Loader2,
  Plus,
  Search,
  Trash2,
  Upload,
} from "lucide-react";
import { api, CsvImportResult, LeadCreateInput, LeadItem } from "../lib/api";
import { ResearchProgressPanel } from "../components/ResearchProgressPanel";
import { TriageBadge } from "../components/TriageBadge";
import { Dialog } from "../components/Dialog";

const ACTIVE_JOB_STATUSES = new Set(["QUEUED", "DISPATCHED", "RUNNING", "RETRYING"]);
const PAGE_SIZE = 50;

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

export const LeadsPage: React.FC = () => {
  const navigate = useNavigate();
  const { jobId: routeJobId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const initialJobId = routeJobId || searchParams.get("job_id") || null;

  const qc = useQueryClient();
  const [searchText, setSearchText] = useState("");
  const [q, setQ] = useState("");
  const [tierFilter, setTierFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(0);
  const [expandedJobId, setExpandedJobId] = useState<string | null>(initialJobId);
  const [showAddForm, setShowAddForm] = useState(false);
  const [createdLead, setCreatedLead] = useState<LeadItem | null>(null);
  const [deletedMessage, setDeletedMessage] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<LeadItem | null>(null);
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

  const { data: capabilities } = useQuery({
    queryKey: ["research-capabilities"],
    queryFn: ({ signal }) => api.getResearchCapabilities({ signal }),
    enabled: showAddForm,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!capabilities) return;
    console.info(
      "[Research Capabilities]",
      `Website crawl: ${capabilities.website_discovery.providers.join(", ")} |`,
      `Web search: ${capabilities.web_search.available ? capabilities.web_search.providers.join(", ") : "Disabled"} |`,
      `News: ${capabilities.news.available ? capabilities.news.providers.join(", ") : "Disabled"} |`,
      `Synthesis: ${capabilities.synthesis.available ? "Enabled (Groq)" : "Deterministic only"}`
    );
    if (capabilities.expected_limitations.length > 0) {
      console.warn(
        "[Research Capabilities Limitation]",
        capabilities.expected_limitations[0]
      );
    }
  }, [capabilities]);

  const { data: leads = [], isLoading, isError, error } = useQuery({
    queryKey: ["leads", q, tierFilter, statusFilter, page],
    queryFn: ({ signal }) =>
      api.listLeads(
        {
          q: q || undefined,
          triage_tier: tierFilter || undefined,
          status: statusFilter || undefined,
          limit: PAGE_SIZE,
          offset: page * PAGE_SIZE,
        },
        { signal }
      ),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => {
      const rows = query.state.data || [];
      return rows.some((l) => l.latest_job_status && ACTIVE_JOB_STATUSES.has(l.latest_job_status)) ? 5000 : false;
    },
  });

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQ(searchText);
      setPage(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchText]);

  const createMutation = useMutation({
    mutationFn: (payload: LeadCreateInput) => api.createLead(payload),
    onSuccess: (lead) => {
      setCreatedLead(lead);
      if (lead.latest_job_id) {
        setExpandedJobId(lead.latest_job_id);
      }
      qc.setQueryData<LeadItem[]>(["leads", "", "", "", 0], (prev) => {
        if (!prev) return [lead];
        const filtered = prev.filter((item) => item.id !== lead.id);
        return [lead, ...filtered].slice(0, PAGE_SIZE);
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
      setExpandedJobId(paramJob);
    }
  }, [routeJobId, searchParams]);

  const importMutation = useMutation({
    mutationFn: (file: File) => api.importLeadsCsv(file),
    onSuccess: (res) => {
      setCsvResult(res);
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (lead: LeadItem) => api.deleteLead(lead.id),
    onSuccess: (_res, lead) => {
      setDeleteTarget(null);
      setDeletedMessage(`Removed lead "${lead.company_name}".`);
      if (createdLead?.id === lead.id) {
        setCreatedLead(null);
      }
      if (lead.latest_job_id && expandedJobId === lead.latest_job_id) {
        setExpandedJobId(null);
        if (routeJobId === lead.latest_job_id) {
          navigate("/leads", { replace: true });
        } else if (searchParams.get("job_id") === lead.latest_job_id) {
          const next = new URLSearchParams(searchParams);
          next.delete("job_id");
          setSearchParams(next, { replace: true });
        }
      }
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
      qc.invalidateQueries({ queryKey: ["companies"] });
      qc.invalidateQueries({ queryKey: ["company-intel"] });
      qc.invalidateQueries({ queryKey: ["research-job"] });
      qc.invalidateQueries({ queryKey: ["json-report"] });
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

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Leads & Research</h1>
          <p className="text-sm text-slate-500">Add leads, import CSVs, and expand any company row to track live verification progress.</p>
        </div>
        <div className="flex items-center gap-2.5">
          <label className="relative inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 focus-within:ring-2 focus-within:ring-indigo-500">
            <Upload className="h-4 w-4" />
            <span>{importMutation.isPending ? "Importing..." : "Import CSV"}</span>
            <input aria-label="Import CSV" type="file" accept=".csv" disabled={importMutation.isPending} onChange={handleCsvChange} className="absolute inset-0 w-full cursor-pointer opacity-0" data-testid="csv-upload-input" />
          </label>
          <button
            type="button"
            onClick={() => setShowAddForm((v) => !v)}
            aria-expanded={showAddForm}
            aria-controls="lead-intake-form"
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            Add Lead
          </button>
        </div>
      </div>

      {createdLead && (
        <div
          role="status"
          className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4 text-sm ${
            createdLead.deduplicated ? "border-amber-200 bg-amber-50 text-amber-900" : "border-emerald-200 bg-emerald-50 text-emerald-900"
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
                onClick={() => setExpandedJobId(createdLead.latest_job_id || null)}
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

      {deletedMessage && (
        <div role="status" className="flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-slate-100 p-4 text-sm text-slate-800">
          <span>{deletedMessage}</span>
          <button
            type="button"
            onClick={() => setDeletedMessage(null)}
            className="text-xs font-medium text-slate-600 hover:text-slate-900"
          >
            Dismiss
          </button>
        </div>
      )}

      {deleteMutation.isError && !deleteTarget && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
          Failed to delete lead: {(deleteMutation.error as Error).message}
        </div>
      )}

      {showAddForm && (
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
              <select
                id="lead-country"
                aria-label="Country"
                value={form.country}
                onChange={(e) => setForm({ ...form, country: e.target.value })}
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="">Not known</option>
                {COUNTRY_OPTIONS.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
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
              <select
                id="lead-industry"
                aria-label="Industry"
                value={form.industry || ""}
                onChange={(e) => setForm({ ...form, industry: e.target.value })}
                className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                <option value="">Select industry (optional)</option>
                {INDUSTRY_OPTIONS.map((ind) => (
                  <option key={ind} value={ind}>
                    {ind}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="lead-depth" className="mb-1 block text-xs font-medium text-slate-700">Research Depth</label>
              <select
                id="lead-depth"
                value={form.depth}
                onChange={(e) => setForm({ ...form, depth: e.target.value as LeadCreateInput["depth"] })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="quick">Quick</option>
                <option value="standard">Standard</option>
                <option value="deep">Deep</option>
              </select>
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
          {createMutation.isPending && (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs font-medium text-indigo-800"
            >
              <Loader2 className="h-4 w-4 shrink-0 animate-spin text-indigo-600" />
              <span>Creating lead and starting research...</span>
            </div>
          )}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              disabled={createMutation.isPending}
              onClick={() => setShowAddForm(false)}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              {createMutation.isPending && <Loader2 className="h-4 w-4 animate-spin" />}
              <span>{createMutation.isPending ? "Starting Research..." : "Create & Start Research"}</span>
            </button>
          </div>
        </form>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-0 basis-full sm:flex-1 sm:basis-64">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            aria-label="Search leads"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Search company, website, or industry..."
            className="w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 py-2 text-sm"
          />
        </div>
        <select
          aria-label="Filter by triage tier"
          value={tierFilter}
          onChange={(e) => { setTierFilter(e.target.value); setPage(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All Triage Tiers</option>
          <option value="LOW">Low</option>
          <option value="MEDIUM">Medium</option>
          <option value="HIGH">High</option>
        </select>
        <select
          aria-label="Filter by lead status"
          value={statusFilter}
          onChange={(e) => { setStatusFilter(e.target.value); setPage(0); }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All Statuses</option>
          <option value="RESEARCHING">Researching</option>
          <option value="COMPLETED">Completed</option>
          <option value="NEEDS_REVIEW">Needs Review</option>
          <option value="APPROVED">Approved</option>
          <option value="REJECTED">Rejected</option>
          <option value="FAILED">Failed</option>
        </select>
      </div>

      {expandedJobId && !leads.some((l) => l.latest_job_id === expandedJobId) && (
        <div className="rounded-xl border border-indigo-200 bg-slate-50/70 p-5 shadow-xs">
          <ResearchProgressPanel
            jobId={expandedJobId}
            onNotFound={() => {
              setExpandedJobId(null);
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

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        {isLoading ? (
          <div role="status" aria-label="Loading leads" className="space-y-3 p-5">
            {[0, 1, 2, 3].map((idx) => (
              <div key={idx} className="h-12 animate-pulse rounded-lg bg-slate-100" />
            ))}
          </div>
        ) : isError ? (
          <div className="p-6 text-sm text-rose-700">Error loading leads: {(error as Error).message}</div>
        ) : leads.length === 0 ? (
          <div className="p-10 text-center">
            <Search className="mx-auto mb-3 h-7 w-7 text-indigo-500" />
            <h2 className="text-base font-semibold text-slate-900">{q || tierFilter || statusFilter ? "No leads matched your filters." : "Start with your first lead"}</h2>
            <p className="mt-2 text-sm text-slate-500">{q || tierFilter || statusFilter ? "Try a different search or clear your filters." : "Add a company or import a CSV to start researching."}</p>
            {Boolean(q || tierFilter || statusFilter) && <button type="button" onClick={() => { setSearchText(""); setTierFilter(""); setStatusFilter(""); }} className="mt-4 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold text-indigo-700">Clear filters</button>}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table aria-label="Leads" className="w-full min-w-[720px] text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-5 py-3">Company</th>
                  <th className="px-5 py-3">Source</th>
                  <th className="px-5 py-3">Country</th>
                  <th className="px-5 py-3">Research Status</th>
                  <th className="px-5 py-3">Triage</th>
                  <th className="px-5 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {leads.map((lead) => {
                  const isExpanded = Boolean(lead.latest_job_id && expandedJobId === lead.latest_job_id);
                  return (
                    <React.Fragment key={lead.id}>
                      <tr className="hover:bg-slate-50">
                        <td className="max-w-xs px-5 py-3">
                          <div className="break-words font-medium text-slate-900">{lead.company_name}</div>
                          <div className="break-all text-xs text-slate-500">{lead.website || "Auto-discovery"}</div>
                          {lead.latest_job_id && (
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              onClick={() => setExpandedJobId(isExpanded ? null : lead.latest_job_id || null)}
                              className="mt-1 inline-flex items-center gap-0.5 text-xs font-medium text-indigo-600 hover:underline"
                            >
                              <span>Progress</span>
                              {isExpanded ? (
                                <ChevronUp className="h-3 w-3" />
                              ) : (
                                <ChevronDown className="h-3 w-3" />
                              )}
                            </button>
                          )}
                        </td>
                        <td className="px-5 py-3 text-xs uppercase text-slate-600">{lead.source}</td>
                        <td className="px-5 py-3 text-slate-700">{lead.country}</td>
                        <td className="px-5 py-3">
                          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                            {lead.latest_job_status || lead.status}
                          </span>
                        </td>
                        <td className="px-5 py-3">
                          <TriageBadge tier={lead.triage_tier} action={lead.triage_action} rule={lead.triage_rule} />
                        </td>
                        <td className="px-5 py-3 text-right">
                          <div className="inline-flex items-center justify-end gap-3 whitespace-nowrap">
                            <Link to={`/companies/${lead.company_id}${lead.latest_job_id ? `?job_id=${lead.latest_job_id}` : ""}`} className="text-xs font-semibold text-indigo-600 hover:underline">
                              Intelligence
                            </Link>
                            <button
                              type="button"
                              onClick={() => {
                                deleteMutation.reset();
                                setDeleteTarget(lead);
                              }}
                              aria-label={`Remove ${lead.company_name}`}
                              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-rose-600 hover:bg-rose-50 hover:text-rose-800"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              Remove
                            </button>
                          </div>
                        </td>
                      </tr>
                      {isExpanded && lead.latest_job_id && (
                        <tr className="bg-slate-50/70">
                          <td colSpan={6} className="px-5 py-4">
                            <ResearchProgressPanel jobId={lead.latest_job_id} />
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {(page > 0 || leads.length === PAGE_SIZE) && (
        <div className="flex items-center justify-between text-xs text-slate-600">
          <span>Showing {page * PAGE_SIZE + 1}–{page * PAGE_SIZE + leads.length}</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page === 0}
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={leads.length < PAGE_SIZE}
              onClick={() => setPage((p) => p + 1)}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      )}

      {deleteTarget && (
        <Dialog titleId="delete-lead-dialog-title" onClose={() => { if (!deleteMutation.isPending) setDeleteTarget(null); }}>
          <div className="space-y-4">
            <h2 id="delete-lead-dialog-title" className="text-base font-semibold text-slate-900">
              Remove Lead
            </h2>
            <p className="text-sm text-slate-600">
              Remove <b>{deleteTarget.company_name}</b>? This deletes the lead and its associated research job data (if no other leads reference the company). This action cannot be undone.
            </p>
            {deleteMutation.isError && (
              <div role="alert" className="rounded-lg bg-rose-50 p-3 text-xs text-rose-700">
                {(deleteMutation.error as Error).message}
              </div>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={deleteMutation.isPending}
                onClick={() => {
                  deleteMutation.reset();
                  setDeleteTarget(null);
                }}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleteMutation.isPending}
                onClick={() => deleteMutation.mutate(deleteTarget)}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
              >
                {deleteMutation.isPending ? "Removing..." : "Confirm Remove"}
              </button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
};
