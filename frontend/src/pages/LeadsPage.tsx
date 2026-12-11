import React, { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Upload } from "lucide-react";
import { api, CsvImportResult, LeadCreateInput } from "../lib/api";
import { PageLoader } from "../components/PageLoader";
import { TriageBadge } from "../components/TriageBadge";

export const LeadsPage: React.FC = () => {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [tierFilter, setTierFilter] = useState("");
  const [showAddForm, setShowAddForm] = useState(false);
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

  const { data: leads = [], isLoading, isError, error } = useQuery({
    queryKey: ["leads", q, tierFilter],
    queryFn: () => api.listLeads({ q: q || undefined, triage_tier: tierFilter || undefined }),
  });

  const createMutation = useMutation({
    mutationFn: (payload: LeadCreateInput) => api.createLead(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["dashboard-stats"] });
      setShowAddForm(false);
      setForm({ company_name: "", website: "", business_email: "", country: "", industry: "", notes: "", depth: "standard" });
    },
  });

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
      website: form.website?.trim() || undefined,
      industry: form.industry?.trim() || undefined,
      notes: form.notes?.trim() || undefined,
    });
  };

  const handleCsvChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) importMutation.mutate(file);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Leads & Auto-Research Intake</h1>
          <p className="text-sm text-slate-500">Every new lead automatically triggers end-to-end verification & triage.</p>
        </div>
        <div className="flex items-center gap-2.5">
          <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
            <Upload className="h-4 w-4" />
            <span>{importMutation.isPending ? "Importing..." : "Import CSV"}</span>
            <input type="file" accept=".csv" onChange={handleCsvChange} className="hidden" data-testid="csv-upload-input" />
          </label>
          <button
            type="button"
            onClick={() => setShowAddForm((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            Add Lead
          </button>
        </div>
      </div>

      {csvResult && (
        <div className="rounded-xl border border-indigo-200 bg-indigo-50 p-4 text-sm text-indigo-900">
          CSV Import complete: <b>{csvResult.created_count}</b> created, <b>{csvResult.deduplicated_count}</b> deduplicated,{" "}
          <b>{csvResult.failed_count}</b> failed (out of {csvResult.total_rows} rows).
        </div>
      )}

      {importMutation.isError && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-700">
          CSV Import error: {(importMutation.error as Error).message}
        </div>
      )}

      {showAddForm && (
        <form onSubmit={handleSubmit} className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4">
          <h2 className="text-base font-semibold text-slate-900">New Lead Intake</h2>
          {createMutation.isError && (
            <div className="rounded-lg bg-rose-50 p-3 text-xs text-rose-700">
              {(createMutation.error as Error).message}
            </div>
          )}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Company Name *</label>
              <input
                required
                value={form.company_name}
                onChange={(e) => setForm({ ...form, company_name: e.target.value })}
                placeholder="Acme Systems Ltd"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Business Email *</label>
              <input
                required
                type="email"
                value={form.business_email}
                onChange={(e) => setForm({ ...form, business_email: e.target.value })}
                placeholder="founder@acmesystems.com"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Country (ISO or Name) *</label>
              <input
                required
                value={form.country}
                onChange={(e) => setForm({ ...form, country: e.target.value })}
                placeholder="US / GB / IN"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Website (optional — auto-discovered if blank)</label>
              <input
                value={form.website || ""}
                onChange={(e) => setForm({ ...form, website: e.target.value })}
                placeholder="https://acmesystems.com"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Industry</label>
              <input
                value={form.industry || ""}
                onChange={(e) => setForm({ ...form, industry: e.target.value })}
                placeholder="SaaS / Healthcare"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-700">Research Depth</label>
              <select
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
            <label className="mb-1 block text-xs font-medium text-slate-700">Notes (kept internal, never sent to external LLMs)</label>
            <textarea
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
              disabled={createMutation.isPending}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              {createMutation.isPending ? "Submitting..." : "Create & Start Research"}
            </button>
          </div>
        </form>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-64">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search company, website, or industry..."
            className="w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 py-2 text-sm"
          />
        </div>
        <select
          value={tierFilter}
          onChange={(e) => setTierFilter(e.target.value)}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
        >
          <option value="">All Triage Tiers</option>
          <option value="LOW">Low</option>
          <option value="MEDIUM">Medium</option>
          <option value="HIGH">High</option>
        </select>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-xs">
        {isLoading ? (
          <PageLoader label="Loading leads..." />
        ) : isError ? (
          <div className="p-6 text-sm text-rose-700">Error loading leads: {(error as Error).message}</div>
        ) : leads.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">No leads matched your filters.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-5 py-3">Company</th>
                  <th className="px-5 py-3">Source</th>
                  <th className="px-5 py-3">Country</th>
                  <th className="px-5 py-3">Research Status</th>
                  <th className="px-5 py-3">Triage</th>
                  <th className="px-5 py-3 text-right">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {leads.map((lead) => (
                  <tr key={lead.id} className="hover:bg-slate-50">
                    <td className="px-5 py-3">
                      <div className="font-medium text-slate-900">{lead.company_name}</div>
                      <div className="text-xs text-slate-500">{lead.website || "Auto-discovery"}</div>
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
                    <td className="px-5 py-3 text-right space-x-3">
                      <Link to={`/companies/${lead.company_id}${lead.latest_job_id ? `?job_id=${lead.latest_job_id}` : ""}`} className="text-xs font-semibold text-indigo-600 hover:underline">
                        Intelligence
                      </Link>
                      {lead.latest_job_id && (
                        <Link to={`/progress/${lead.latest_job_id}`} className="text-xs font-medium text-slate-600 hover:underline">
                          Progress
                        </Link>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
