import { useEffect, useRef } from "react";
import { keepPreviousData, queryOptions, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, type LeadItem } from "./api";

export const LEADS_PAGE_SIZE = 50;

/** "finished" leads have a report (complete or partial), "failed" includes cancelled, "active" is every other lead. */
export type LeadGroup = "active" | "finished" | "failed";
export type LeadQueryGroup = LeadGroup | "all";

const GROUP_BY_JOB_STATUS: Record<string, LeadGroup | undefined> = {
  COMPLETED: "finished",
  PARTIAL: "finished",
  FAILED: "failed",
  CANCELLED: "failed",
};

export const leadGroup = (lead: LeadItem): LeadGroup => GROUP_BY_JOB_STATUS[lead.latest_job_status || ""] || "active";

export interface LeadFilters {
  q: string;
  tier: string;
  status: string;
}

export const NO_LEAD_FILTERS: LeadFilters = { q: "", tier: "", status: "" };

export function leadsQuery(group: LeadQueryGroup, filters: LeadFilters = NO_LEAD_FILTERS, page = 0) {
  return queryOptions({
    queryKey: ["leads", group, filters.q, filters.tier, filters.status, page],
    queryFn: ({ signal }) =>
      api.listLeads(
        {
          q: filters.q || undefined,
          triage_tier: filters.tier || undefined,
          status: filters.status || undefined,
          research: group === "all" ? undefined : group,
          limit: LEADS_PAGE_SIZE,
          offset: page * LEADS_PAGE_SIZE,
        },
        { signal }
      ),
  });
}

export function prefetchLeads(qc: QueryClient): void {
  void qc.prefetchQuery(leadsQuery("active"));
  void qc.prefetchQuery(leadsQuery("finished"));
  void qc.prefetchQuery(leadsQuery("failed"));
}

const isRunning = (lead: LeadItem) => Boolean(lead.latest_job_id) && leadGroup(lead) === "active";

/** Leads in progress, kept up to date. When one stops, the completed and failed lists are refreshed too. */
export function useActiveLeads(page = 0) {
  const qc = useQueryClient();
  const query = useQuery({
    ...leadsQuery("active", NO_LEAD_FILTERS, page),
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) => ((state.data || []).some(isRunning) ? 5000 : false),
  });

  const runningJobIds = (query.data || []).filter(isRunning).map((lead) => lead.latest_job_id).join();
  const previousJobIds = useRef(runningJobIds);
  useEffect(() => {
    const stopped = previousJobIds.current.split(",").some((id) => id && !runningJobIds.includes(id));
    previousJobIds.current = runningJobIds;
    if (stopped) {
      void qc.invalidateQueries({ queryKey: ["leads", "all"] });
      void qc.invalidateQueries({ queryKey: ["leads", "finished"] });
      void qc.invalidateQueries({ queryKey: ["leads", "failed"] });
    }
  }, [runningJobIds, qc]);

  return query;
}
