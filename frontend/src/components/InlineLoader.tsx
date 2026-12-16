import { LoaderCircle } from "lucide-react";

export function InlineLoader({ label }: { label: string }) {
  return (
    <div role="status" className="inline-flex items-center gap-2 text-sm text-slate-600">
      <LoaderCircle aria-hidden="true" className="h-4 w-4 shrink-0 text-indigo-600 motion-safe:animate-spin" />
      <span>{label}</span>
    </div>
  );
}
