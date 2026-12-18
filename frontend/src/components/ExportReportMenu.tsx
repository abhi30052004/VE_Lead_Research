import React, { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, Download, FileCode2, FileSpreadsheet, FileText, Loader2 } from "lucide-react";

import { api } from "../lib/api";
import { saveFile } from "../lib/saveFile";

export type ExportFormat = "pdf" | "docx" | "markdown";

export interface ExportReportMenuProps {
  jobId: string;
  companyName: string;
  researchDate?: string | null;
  isPartial?: boolean;
  variant?: "primary" | "secondary";
  onError?: (message: string) => void;
}

const FORMAT_OPTIONS: ReadonlyArray<{
  format: ExportFormat;
  ext: string;
  label: string;
  description: string;
  Icon: React.ComponentType<{ className?: string }>;
}> = [
  { format: "pdf", ext: "pdf", label: "Download PDF", description: "Print-ready A4 report", Icon: FileText },
  { format: "docx", ext: "docx", label: "Download Word (.docx)", description: "Editable Word document", Icon: FileSpreadsheet },
  { format: "markdown", ext: "md", label: "Download Markdown (.md)", description: "Clean portable Markdown", Icon: FileCode2 },
];

export function buildClientExportFilename(companyName: string, researchDate: string | null | undefined, ext: string): string {
  const safeName = (companyName || "")
    .trim()
    .replace(/[^\p{L}\p{N}]+/gu, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 60) || "Company";
  const datePart = researchDate ? researchDate.slice(0, 10) : new Date().toISOString().slice(0, 10);
  return `${safeName}_Intelligence_Report_${datePart}.${ext}`;
}

export const ExportReportMenu: React.FC<ExportReportMenuProps> = ({
  jobId,
  companyName,
  researchDate,
  isPartial = false,
  variant = "primary",
  onError,
}) => {
  const [open, setOpen] = useState(false);
  const [exportingFormat, setExportingFormat] = useState<ExportFormat | null>(null);
  const [feedback, setFeedback] = useState<{ type: "success" | "error"; message: string } | null>(null);
  const inFlightRef = useRef(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function handleOutside(event: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    function handleEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [open]);

  useEffect(() => {
    if (feedback?.type !== "success") return;
    const timer = window.setTimeout(() => setFeedback(null), 4000);
    return () => window.clearTimeout(timer);
  }, [feedback]);

  async function handleExport(format: ExportFormat, ext: string, label: string) {
    if (inFlightRef.current || !jobId) return;
    inFlightRef.current = true;
    setExportingFormat(format);
    setFeedback(null);
    setOpen(false);
    onError?.("");
    try {
      const blob = await api.downloadReportBlob(jobId, format);
      const filename = buildClientExportFilename(companyName, researchDate, ext);
      saveFile(blob, filename);
      setFeedback({ type: "success", message: `${label.replace("Download ", "")} exported` });
    } catch (err) {
      const msg = (err as Error)?.message || "Failed to export report";
      setFeedback({ type: "error", message: msg });
      onError?.(msg);
    } finally {
      inFlightRef.current = false;
      setExportingFormat(null);
    }
  }

  const isExporting = exportingFormat !== null;
  const triggerClasses =
    variant === "primary"
      ? "inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-indigo-700 disabled:opacity-60"
      : "inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-sm transition-colors hover:bg-slate-50 disabled:opacity-60";

  return (
    <div className="inline-flex items-center gap-2">
      <div ref={menuRef} className="relative inline-block">
        <button
          type="button"
          aria-haspopup="menu"
          aria-expanded={open}
          disabled={isExporting}
          onClick={() => setOpen((prev) => !prev)}
          className={triggerClasses}
        >
          {isExporting ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : (
            <Download className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          <span>{isExporting ? "Exporting…" : "Export Report"}</span>
          <ChevronDown
            className={`h-3.5 w-3.5 transition-transform duration-150 ${open ? "rotate-180" : ""}`}
            aria-hidden="true"
          />
        </button>

        {open && (
          <div
            role="menu"
            aria-label="Export report format"
            className="absolute right-0 z-50 mt-1.5 w-60 rounded-xl border border-slate-200 bg-white py-1.5 shadow-lg ring-1 ring-slate-950/5 dark:border-white/[0.1] dark:bg-[#141720] dark:ring-white/[0.06]"
          >
            {isPartial && (
              <div className="mx-2 mb-1 rounded-lg bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-800 dark:bg-amber-500/15 dark:text-amber-300">
                Partial Research Report
              </div>
            )}
            {FORMAT_OPTIONS.map(({ format, ext, label, description, Icon }) => (
              <button
                key={format}
                type="button"
                role="menuitem"
                disabled={isExporting}
                onClick={() => void handleExport(format, ext, label)}
                className="group flex w-full items-start gap-2.5 px-3 py-2 text-left transition-colors hover:bg-emerald-50/70 hover:text-emerald-900 dark:hover:bg-[#00C4A7]/15 dark:hover:text-[#00E5B8] disabled:opacity-50"
              >
                <Icon
                  className="mt-0.5 h-4 w-4 shrink-0 text-slate-500 transition-colors group-hover:text-emerald-700 dark:text-slate-400 dark:group-hover:text-[#00E5B8]"
                  aria-hidden="true"
                />
                <div className="min-w-0">
                  <div className="text-xs font-medium text-slate-800 transition-colors dark:text-slate-100 dark:group-hover:text-[#00E5B8]">
                    {label}
                  </div>
                  <div className="text-[11px] text-slate-500 dark:text-slate-400">{description}</div>
                </div>
              </button>
            ))}
          </div>
        )}
      </div>

      {feedback?.type === "success" && (
        <span role="status" className="inline-flex items-center gap-1 text-xs font-medium text-emerald-700">
          <Check className="h-3.5 w-3.5" aria-hidden="true" />
          {feedback.message}
        </span>
      )}
      {feedback?.type === "error" && !onError && (
        <span role="alert" className="text-xs font-medium text-rose-700">
          {feedback.message}
        </span>
      )}
    </div>
  );
};
