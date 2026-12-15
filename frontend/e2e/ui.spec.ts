import { test, expect } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { mockApi } from './fixtures';
import report from './report-fixture.json' with { type: 'json' };

test('dashboard is accessible and fits the viewport', async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await mockApi(page);
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Lead Research Dashboard' })).toBeVisible();
  await expect(page.getByText('Acme Systems', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations).toEqual([]);
  await page.screenshot({ path: `artifacts/dashboard-${testInfo.project.name}.png`, fullPage: true });
  expect(errors).toEqual([]);
});

test('lead intake labels, submission and filter recovery', async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on('pageerror', e => errors.push(e.message));
  await mockApi(page);
  await page.goto('/leads');
  await page.getByRole('button', { name: 'Add Lead', exact: true }).click();
  await page.getByLabel('Company Name').fill('Example Research');
  await page.getByLabel('Country', { exact: true }).selectOption('US');
  await page.getByLabel('Research Depth').selectOption('deep');
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: `artifacts/intake-${testInfo.project.name}.png`, fullPage: true });
  const request = page.waitForRequest(r => r.url().endsWith('/leads') && r.method() === 'POST');
  await page.getByRole('button', { name: 'Create & Start Research' }).click();
  expect((await request).postDataJSON()).toMatchObject({ company_name: 'Example Research', country: 'US', depth: 'deep' });
  await expect(page.getByRole('status').filter({ hasText: 'Example Research' })).toBeVisible();
  await page.getByLabel('Search leads').fill('missing');
  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(page.getByLabel('Search leads')).toHaveValue('');
  expect(errors).toEqual([]);
});

test('navigation and token dialog support keyboard dismissal', async ({ page }, testInfo) => {
  await mockApi(page);
  await page.goto('/');
  if (testInfo.project.name === 'desktop') {
    await page.getByRole('button', { name: 'Collapse sidebar' }).click();
    await expect(page.locator('.app-sidebar')).toHaveCSS('width', '80px');
    await expect(page.getByRole('link', { name: 'Leads & Research' })).toBeVisible();
    await page.getByRole('button', { name: 'Expand sidebar' }).click();
    await expect(page.locator('.app-sidebar')).toHaveCSS('width', '288px');
  }
  if (testInfo.project.name === 'mobile') await page.getByRole('button', { name: 'Open navigation' }).click();
  await page.getByRole('link', { name: 'Leads & Research' }).click();
  await expect(page.getByRole('heading', { name: 'Leads & Research', level: 1 })).toBeVisible();
  if (testInfo.project.name === 'mobile') {
    await expect(page.getByRole('navigation')).toBeHidden();
    await page.getByRole('button', { name: 'Open navigation' }).click();
  }
  const trigger = page.getByRole('button', { name: 'PAT', exact: true });
  await trigger.click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page.getByLabel('Personal Access Token', { exact: true })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(page.getByRole('button', { name: 'Apply', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

test('login form is accessible and reaches dashboard', async ({ page }, testInfo) => {
  await mockApi(page, false);
  await page.goto('/');
  await page.getByLabel('Username or Email').fill('alex');
  await page.getByLabel('Password', { exact: true }).fill('test-only-password');
  await page.getByRole('button', { name: 'Show password', exact: true }).click();
  await expect(page.getByLabel('Password', { exact: true })).toHaveAttribute('type', 'text');
  expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);
  await page.screenshot({ path: `artifacts/login-${testInfo.project.name}.png`, fullPage: true });
  await page.getByRole('button', { name: 'Login', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Lead Research Dashboard' })).toBeVisible();
});

test('demo login signs in with one click', async ({ page }) => {
  await mockApi(page, false);
  await page.goto('/');
  const request = page.waitForRequest(r => r.url().endsWith('/auth/login') && r.method() === 'POST');
  await page.getByRole('button', { name: 'Log in as admin', exact: true }).click();
  expect((await request).postDataJSON()).toMatchObject({ username: 'admin' });
  await expect(page.getByRole('heading', { name: 'Lead Research Dashboard' })).toBeVisible();
});

test('dashboard failure offers a working retry', async ({ page }) => {
  await mockApi(page);
  let fail = true;
  await page.route('**/research/dashboard/stats', async route => {
    if (!fail) return route.fallback();
    await route.fulfill({ status: 503, json: { success: false, error: { message: 'Temporarily unavailable' } } });
  });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible({ timeout: 15000 });
  fail = false;
  await page.getByRole('button', { name: 'Try again' }).click();
  await expect(page.getByRole('heading', { name: 'Lead Research Dashboard' })).toBeVisible();
});

test('Microsoft failed research does not promise automatic queue recovery', async ({ page }) => {
  await mockApi(page);
  await page.route('**/research/microsoft-failed?*', route => route.fulfill({ json: { success: true, data: {
    id: 'microsoft-failed', company_id: 'microsoft', company_name: 'Microsoft', company_country: 'US',
    status: 'FAILED', current_stage: 'WAITING_FOR_WORKER', progress_pct: 85, depth: 'standard', retry_count: 0,
    created_at: '2026-12-14T09:56:19Z', started_at: '2026-12-14T09:56:24Z', completed_at: '2026-12-14T09:57:50Z',
    error_message: "Queue dispatch delayed (run_a1_website_investigator() got an unexpected keyword argument 'budget'). Retained safely for automatic retry.",
    partial_results: {}, agent_runs: [], report: null,
  } } }));
  await page.goto('/progress/microsoft-failed');
  await expect(page.getByRole('heading', { name: 'Research Progress: Microsoft' })).toBeVisible();
  await expect(page.getByText('Status: FAILED', { exact: true })).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('Research execution failed');
  await expect(page.getByRole('alert')).not.toContainText('automatic retry');
  await expect(page.getByRole('button', { name: 'Retry Job' })).toBeVisible();
  await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '85');
  await expect(page.getByText(/Ended:/)).toBeVisible();
});

test('report page shows intelligence sections and filterable sources', async ({ page }) => {
  await mockApi(page);
  await page.route('**/reports/job-1/json', route => route.fulfill({ json: { success: true, data: report } }));
  await page.route('**/favicon.ico', route => route.abort());
  await page.goto('/reports?job_id=job-1');
  await expect(page.getByRole('heading', { name: 'Leadership' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Research Sources & Evidence' })).toBeVisible();
  const list = page.getByRole('list', { name: 'Sources checked' });
  await list.getByText('Official website', { exact: true }).click();
  await expect(list.getByRole('link', { name: /^S\d+ — / }).first()).toBeVisible();
  expect((await new AxeBuilder({ page }).include('article').analyze()).violations).toEqual([]);
  await page.getByRole('button', { name: 'Failed', exact: true }).click();
  await expect(list.getByText('GDELT news index')).toBeVisible();
  await expect(list.getByText('Official website', { exact: true })).toHaveCount(0);
  await page.getByLabel('Source references').first().getByRole('button').first().click();
  await expect(list.locator('li[data-reference]:focus')).toBeInViewport();
  expect((await new AxeBuilder({ page }).include('article').analyze()).violations).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test('a lead can be submitted without a country', async ({ page }) => {
  await mockApi(page);
  await page.goto('/leads');
  await page.getByRole('button', { name: 'Add Lead', exact: true }).click();
  await page.getByLabel('Company Name').fill('Example Research');
  const request = page.waitForRequest(r => r.url().endsWith('/leads') && r.method() === 'POST');
  await page.locator('#lead-intake-form button[type=submit]').click();
  expect((await request).postDataJSON()).not.toHaveProperty('country');
});
