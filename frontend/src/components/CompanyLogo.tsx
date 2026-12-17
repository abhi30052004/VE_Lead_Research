import { useState } from "react";
import { Building2 } from "lucide-react";
import type { ReportSource } from "../lib/api";

interface CompanyLogoProps {
  domain?: string | null;
  sources?: ReportSource[];
  size?: "sm" | "lg";
}

export function CompanyLogo({ domain, sources, size = "sm" }: CompanyLogoProps) {
  const [failed, setFailed] = useState(false);
  let logoOrigin = "";
  const websiteSource = sources?.find((s) => s.source_type === "official_website" && /^https:\/\//i.test(s.url));
  if (websiteSource) {
    try {
      logoOrigin = new URL(websiteSource.url).origin;
    } catch {
      logoOrigin = "";
    }
  } else if (domain) {
    const cleanDom = domain.trim().replace(/^https?:\/\//i, "").split("/")[0];
    if (cleanDom) logoOrigin = `https://${cleanDom}`;
  }

  const iconClass = size === "lg" ? "h-5 w-5" : "h-4 w-4";
  const imgClass = size === "lg" ? "h-7 w-7 rounded object-contain" : "h-5 w-5 rounded object-contain";
  const px = size === "lg" ? 28 : 20;

  if (!logoOrigin || failed) {
    return <Building2 className={iconClass} aria-hidden="true" />;
  }
  return (
    <img
      src={`${logoOrigin}/favicon.ico`}
      alt=""
      width={px}
      height={px}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className={imgClass}
    />
  );
}
