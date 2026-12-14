Implement Phase 10: Evidence-Grounded Company Intelligence Report and Final Fact Checker.
Follow all PROJECT MASTER INSTRUCTIONS.
Extend the existing CompanyReport schema and report generation services.
Generate a structured report containing:
Executive summary.
Company identity and verification status.
Website and domain intelligence.
Legal and registration information.
Online presence and reputation.
Business activity and credibility.
Financial information and business maturity.
News and regulatory findings.
Risk indicators.
VE service opportunities.
Five-dimensional scorecard.
Recommended action.
Missing information and research limitations.
Evidence and references.
Research date, duration, provider usage and completion status.
The report generator must consume validated claims rather than unrestricted raw webpage content.
Every material factual statement must reference valid supporting evidence.
Implement an independent final fact-checking stage that:
Verifies all referenced evidence IDs exist.
Verifies evidence belongs to the resolved company.
Checks that source excerpts support the associated claims.
Rejects invented URLs and unsupported numerical information.
Detects inconsistent dates, company names and registration numbers.
Distinguishes self-reported claims from independently verified information.
Ensures sales recommendations are labelled as inferences.
Preserves deterministic risk and triage decisions.
Removes or downgrades unsupported statements.
If fact-checking fails, regenerate only the affected section within a bounded retry budget.
If it still fails, publish a deterministic partial report with explicit limitations.
Retain JSON, Markdown and PDF export.
PDF reports must include clickable references, readable tables, page numbers and consistent formatting.
Persist final report data in Neon.
Do not require permanent local report files.
Add tests for citation integrity, unsupported claims, PDF rendering, partial reports and score consistency.
 