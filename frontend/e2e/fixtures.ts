import type { Page } from '@playwright/test';

export async function mockApi(page: Page, authenticated = true) {
  if (authenticated) await page.addInitScript(() => localStorage.setItem('ve_pat_token', 'test-only-token'));
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url());
    let data: unknown = [];
    if (url.pathname.endsWith('/auth/config')) data = { demo_mode: true, demo_username: 'admin', app_env: 'development' };
    if (url.pathname.endsWith('/auth/me')) data = { id: 'test', full_name: 'Alex Morgan', email: 'alex@example.com', role: 'admin', is_active: true };
    if (url.pathname.endsWith('/auth/login')) data = { token: 'test-only-token' };
    if (url.pathname.endsWith('/health/ready')) data = { research_ready: true, database: true, worker: { detail: 'Ready', active_tasks: 2 }, outbox: { pending: 0 } };
    if (url.pathname.endsWith('/dashboard/stats')) data = {
      total_leads: 128, research_completed: 96, research_running: 12, research_queued: 10, research_failures: 3,
      triage_distribution: { LOW: 64, MEDIUM: 24, HIGH: 8 },
      opportunity_overview: { average_opportunity_score: 72, high_opportunity_count: 38 },
      recent_research: [{ job_id: 'job-1', company_id: 'company-1', company_name: 'Acme Systems', domain: 'acme.example', country: 'US', status: 'COMPLETED', progress_pct: 100, triage_tier: 'LOW', triage_action: 'PROCEED', risk: 12, opportunity: 84 }],
    };
    if (url.pathname.endsWith('/leads') && route.request().method() === 'POST') data = { ...route.request().postDataJSON(), id: 'new-lead', company_id: 'company-2', status: 'QUEUED', latest_job_id: 'job-2' };
    if (url.pathname.endsWith('/research/job-2')) data = {
      id: 'job-2', company_id: 'company-2', company_name: 'Example Research', company_country: 'US', status: 'QUEUED',
      current_stage: 'QUEUED', progress_pct: 0, depth: 'deep', retry_count: 0, created_at: '2026-12-15T09:00:00Z',
      started_at: null, completed_at: null, error_message: null, partial_results: {}, agent_runs: [], report: null,
    };
    await route.fulfill({ json: { success: true, data, error: null } });
  });
}
