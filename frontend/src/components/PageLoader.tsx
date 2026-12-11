import { LoaderCircle } from "lucide-react";

export function PageLoader({ label = "Loading…", inline = false }: { label?: string; inline?: boolean }) {
  const layout = inline
    ? "inline-flex gap-2"
    : "pointer-events-none absolute inset-0 flex flex-col justify-center gap-3 px-4 text-center";
  return (
    <div
      role="status"
      data-testid={inline ? undefined : "ve-page-loader"}
      className={`${layout} items-center text-sm text-slate-600`}
    >
      <span aria-hidden="true" className={inline ? "shrink-0" : "grid h-16 w-16 shrink-0 place-items-center rounded-full bg-indigo-50"}>
        <LoaderCircle className={`text-indigo-600 motion-safe:animate-spin ${inline ? "h-4 w-4" : "h-9 w-9"}`} />
      </span>
      <span>{label}</span>
    </div>
  );
}
