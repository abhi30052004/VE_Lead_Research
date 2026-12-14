# AutoRepair implementation record

Specification: `mds/AutoRepair.md`. Branch `autorepair` (not pushed). Delivered in batches.

## Batch 1: entity resolution (Fixes 2, 3, 4, 5) - done 2026-12-14

| Fix | Root cause | Change |
|---|---|---|
| 2 Wikidata discovery | `discover_company` ignored the requested country and identifiers; exact name/alias only | Country, LEI/CIK and P1448 official-name aware; strict name variants (no fuzzy); jurisdiction/identifier conflicts rejected with reasons; deterministic ranking, selection withheld on ties |
| 3 Website selection | First-inserted candidate fetched; accepted if the page merely contained the name | Candidates ranked (P856, lead input, email, search, convergence, jurisdiction TLD, Wikidata order); validated within `ENTITY_MAX_WEBSITE_VALIDATIONS`; positive ownership evidence required; rejections persisted |
| 4 Consolidation | Wikidata, registry and website scored as separate candidates; registration numbers of different schemes compared | `CanonicalEntity` merges sources only when corroborated; same-scheme identifier comparison only; RESOLVED needs two independent source families and no contradiction; parent/subsidiary/foreign same-name never merged |
| 5 Graph propagation | Only a website URL propagated; privacy filter ran in parallel with external discovery | Privacy filter -> entity resolution ordering (and guard); `original_input` preserved; `research_identity` from RESOLVED entities only; A2/A7 get legal name, all investigators validated name/jurisdiction; A7 uses canonical CIK |

Also: crawl test isolated from local `.env` (`ENABLE_CRAWL4AI`).

Key files: `backend/app/services/pipeline/identity.py` (new), `providers/knowledge.py`, `orchestrator/entity_resolver.py`,
`orchestrator/graph.py`, `agents/a7_financial.py`, `schemas/research.py`, `core/config.py`.
Tests: `backend/tests/test_autorepair_entity.py` (23 tests).

### Test results
Offline suite: 166 passed, 0 failed, 27 skipped (skips need `TEST_DATABASE_URL`, an isolated Neon branch).

Live read-only smoke (no database; Wikidata, Wikipedia, GLEIF, Companies House, public websites; Tavily/SEC off):

| Input | Result |
|---|---|
| Microsoft, WORLDWIDE | RESOLVED; microsoft.com via Wikidata P856; CIK 789019, LEI INR2EJN1ERAN0W5ZP974 |
| Microsoft, US | RESOLVED; plus GLEIF LEI match; legal name MICROSOFT CORPORATION |
| Microsoft, GB | AMBIGUOUS; US parent not merged; Companies House returned several records |
| Tesco, GB | RESOLVED; tescoplc.com; TESCO PLC (Companies House 00445790) |
| Mercury, WORLDWIDE | AMBIGUOUS; several same-name entities, selection withheld |
| Virtual Employee, IN | RESOLVED; virtualemployee.com (JSON-LD) + GLEIF legal name |

Groq: key valid, configured model listed, but `GROQ_FREE_ALLOWANCE_CONFIRMED=false` blocks all Groq calls.

### Not yet done
End-to-end workflow run (needs isolated Neon test branch); SEC live checks (needs `SEC_EDGAR_USER_AGENT`).

## Batch 2 (next): Fixes 1, 6, 7, 10
## Batch 3: Fixes 9, 11, 12, 8, 13 and the full regression suite
