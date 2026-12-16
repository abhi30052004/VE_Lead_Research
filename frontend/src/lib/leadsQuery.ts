import { queryOptions, type QueryClient } from "@tanstack/react-query";
import { api } from "./api";

export const LEADS_PAGE_SIZE = 50;

/** "finished" leads have a report (complete or partial); every other lead is "open". */
export type LeadGroup = "open" | "finished";

export interface LeadFilters {
  q: string;
  tier: string;
  status: string;
}

export const NO_LEAD_FILTERS: LeadFilters = { q: "", tier: "", status: "" };

export function leadsQuery(group: LeadGroup, filters: LeadFilters = NO_LEAD_FILTERS, page = 0) {
  return queryOptions({
    queryKey: ["leads", group, filters.q, filters.tier, filters.status, page],
    queryFn: ({ signal }) =>
      api.listLeads(
        {
          q: filters.q || undefined,
          triage_tier: filters.tier || undefined,
          status: filters.status || undefined,
          research: group,
          limit: LEADS_PAGE_SIZE,
          offset: page * LEADS_PAGE_SIZE,
        },
        { signal }
      ),
  });
}

export function prefetchLeads(qc: QueryClient): void {
  void qc.prefetchQuery(leadsQuery("open"));
  void qc.prefetchQuery(leadsQuery("finished"));
}
