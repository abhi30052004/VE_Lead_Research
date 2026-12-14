Implement Phase 11: VE Lead Intelligence Frontend Upgrade.
Follow all PROJECT MASTER INSTRUCTIONS.
Upgrade the existing React, TypeScript, Tailwind CSS and TanStack Query frontend.
Preserve authentication, RBAC, existing navigation and working API integrations.
Required pages:
Dashboard.
Lead Management.
Live Research Progress.
Company Intelligence.
Evidence Explorer.
Conflict Resolution.
VE Sales Opportunities.
Review Queue.
Reports.
Provider Health and Usage.
Application Settings.
Dashboard:
Total leads, completed jobs, partial jobs and failed jobs.
Risk distribution and opportunity distribution.
High-priority leads.
Recent research activity.
Provider and queue health.
Neon database connectivity.
Free-provider quota consumption.
Lead intake:
Company name required.
Website, country, industry and business email optional.
No GST, PAN or confidential documents required.
Single lead and CSV upload.
Automatic research initiation.
Research progress:
Display actual backend progress using SSE.
Show agent execution states, failures and retries.
Show targeted additional research rounds.
Show partial results and missing information.
Support cancel and retry.
Do not simulate progress using fake timers.
Company intelligence:
Executive summary and recommended action.
Five independent scores.
Eight research categories.
Expandable evidence-backed findings.
Verification status labels.
Source URLs, excerpts and retrieval dates.
Material contradictions and missing information.
VE service recommendations with supporting evidence.
Reports:
JSON, Markdown and PDF export.
Historical research runs.
Fact-checking and research completeness status.
Provider administration:
Free-only mode.
Configured providers and actual health.
Quota consumption and fallback events.
Paid API expenditure.
Never expose API keys or database credentials.
Implement loading, empty, error and partial-data states.
Ensure responsive design, accessibility and consistent UI components.
Do not populate production screens with hardcoded company results or fabricated statistics.
Add frontend component tests and API integration tests.