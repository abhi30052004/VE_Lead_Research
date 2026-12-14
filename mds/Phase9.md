Implement Phase 9: Evidence-Weighted Deterministic Scoring and Lead Qualification.
Follow all PROJECT MASTER INSTRUCTIONS.
Upgrade the existing scoring.py and triage.py modules.
Retain five independent scores from 0 to 100:
identity_confidence
credibility
risk
opportunity
research_coverage
Requirements:
Use deterministic Python rules for final scoring.
Do not allow LLM-generated numbers to directly determine final scores.
Associate every score contribution with supporting evidence IDs and reasoning.
Weight evidence by relevance, authority, entity match and verification status.
Prevent duplicated score contributions from correlated evidence.
Reduce research coverage when required information is unavailable.
Do not increase risk solely because information is missing.
Distinguish domain age from company incorporation age.
Do not treat valid TLS as proof of business legitimacy.
Do not treat free email addresses or new domains as proof of fraud.
Keep opportunity independent of risk.
Version scoring rules and preserve historical score calculations.
Retain triage outcomes:
PROCEED: sufficient identity confidence and coverage, no material unresolved warning signs.
REVIEW: ambiguous identity, material conflicts, insufficient coverage or incomplete research.
ESCALATE: significant evidence-supported risk or strongly matched official regulatory warnings.
Treat the existing numeric thresholds as provisional and calibrate them against a benchmark dataset.
Never describe heuristic scores as calibrated probabilities unless independently validated.
Preserve human review and override functionality with audit logs.
Add tests for false positives, conflicting evidence, missing information, duplicate risk indicators, genuine startups and high-opportunity high-risk companies.