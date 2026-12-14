Implement Phase 12: Comprehensive QA, Research Accuracy Benchmark and Security Validation.
Follow all PROJECT MASTER INSTRUCTIONS.
Expand the existing test suite instead of replacing it.
Create a benchmark dataset containing at least 100 company research cases using public reference information and synthetic adversarial fixtures.
Include established public companies, private SMEs, startups, similarly named companies, inactive companies and companies with limited public information.
Evaluate:
Entity identification accuracy and abstention rate.
Legal registration verification accuracy.
Factual claim precision.
Citation support accuracy.
Cross-company evidence contamination.
Research completeness.
Risk false-positive and false-negative rates.
VE opportunity recommendation relevance.
Provider failure recovery.
Paid API expenditure.
Research latency and provider consumption.
Proposed acceptance targets:
At least 98% correct entity identification among resolved benchmark cases.
Report unresolved identity cases separately.
All material factual claims must have supporting evidence.
Zero invented registration numbers, financial figures or citations in benchmark results.
Zero unsupported fraud allegations.
Zero paid API expenditure.
All tested provider failure scenarios handled gracefully.
No local persistent database created.
No confidential information sent to external providers.
Test infrastructure failures:
Neon unavailable or slow.
Redis disconnected.
Celery worker restart.
Duplicate job delivery.
Search quota exhausted.
LLM quota exhausted.
Website timeout.
HTTP 403 and 429.
CAPTCHA and authentication restrictions.
Invalid structured AI output.
Missing registry information.
Security testing:
SSRF and DNS rebinding.
Malicious redirects.
Prompt injection in crawled content.
Secret leakage.
Unauthorized API access.
RBAC violations.
Webhook replay.
Malicious CSV input and spreadsheet formula injection.
Stored XSS in research evidence.
Browser network restrictions.
Unsafe report content.
Use mocked providers for repeatable tests and controlled live-provider smoke tests for integration validation.
Use a separate Neon test environment. Never use production lead data for testing.
Generate docs/BENCHMARK_RESULTS.md with actual measurements, failed cases, limitations and reproducible commands.
Do not claim production readiness until acceptance criteria have been evaluated.