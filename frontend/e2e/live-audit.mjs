// Read-only browser walkthrough of the locally running site. No API mocks.
import { chromium } from '@playwright/test';
import { mkdir } from 'node:fs/promises';
await mkdir('artifacts', { recursive: true });
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
page.on('pageerror', error => console.log('PAGE ERROR:', error.message));
page.on('response', response => { if (response.status() >= 400) console.log('HTTP ERROR:', response.status(), new URL(response.url()).pathname); });
try {
  await page.goto('http://127.0.0.1:5173');
  await page.getByRole('button', { name: 'Log in as admin', exact: true }).click({ timeout: 30000 });
  await page.getByRole('heading', { name: 'Lead Research Dashboard' }).waitFor({ timeout: 60000 });
  console.log('DASHBOARD:', (await page.locator('main').innerText()).slice(0, 1400));
  await page.screenshot({ path: 'artifacts/live-dashboard.png', fullPage: true });
  await page.getByRole('link', { name: 'Research Progress', exact: true }).click();
  await page.getByRole('heading', { name: /Research Progress:/ }).waitFor({ timeout: 30000 });
  console.log('PROGRESS:', (await page.locator('main').innerText()).slice(0, 1200));
  await page.screenshot({ path: 'artifacts/live-progress.png', fullPage: true });
  for (const [name, heading] of [
    ['Leads Intake', 'Leads & Auto-Research Intake'], ['Review Queue', 'Human Review Queue'],
    ['Reports', 'Reports and exports'], ['Evidence Explorer', 'Evidence Explorer'], ['Conflicts', 'Conflict Resolution'],
    ['VE Opportunities', 'VE Sales Opportunities'], ['Providers & LLM', /Providers/], ['Settings', 'Application Settings'],
  ]) {
    await page.getByRole('link', { name, exact: true }).click();
    await page.getByRole('heading', { name: heading, level: 1 }).waitFor({ timeout: 60000 });
    await page.getByText(/^Loading .+/).first().waitFor({ state: 'hidden', timeout: 60000 });
    console.log('PAGE:', name, (await page.locator('main').innerText()).slice(0, 1800));
  }
} finally { await browser.close(); }
