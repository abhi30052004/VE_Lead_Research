# Implementation report

Date: 2026-12-15. Branch `improve/batch-1`, from `d15b5db`. Nothing has been pushed or deployed, and no database has been changed. Details for each item, with files and tests, are in `IMPLEMENTATION_PROGRESS.md`.

## What was done

| Batch | Commit | Result |
|---|---|---|
| 1 | `ad6982e` | Default admin password, open CORS and nine research defects fixed |
| 2 | `d104e4f` | One shared research budget, no pointless reruns, no mixing of old and new runs, token scopes enforced |
| 3 | `6ac05ab` | No guessed website for ambiguous companies, evidence stored once, planned searches run |
| 4 | `b75f722` | Browser tests updated |
| 5 | `66adf39` | Cleanup inventory |
| 6 | `c5a08c6` | Unused code, Ollama and SearXNG removed; review sites refused as company websites |
| 7 | `ecf3d00` | Optional country, 11 report sections, Research Sources & Evidence, remaining documents |
| 8 | Not committed when written | Open vacancies from Greenhouse, Lever and Ashby job boards |
| 9 | Not committed when written | Research Sources & Evidence redesigned to the owner's mock-up; local queue start script |

## Batch 7 changes

| Change | Reason |
|---|---|
| Country is optional in the form, CSV, webhook, CRM and MCP | A missing country now means worldwide research instead of a refused lead |
| 11 new report sections; each is filled with cited findings or listed with a reason | Collected facts were not shown |
| Research Sources & Evidence | Shows every source tried, what happened, and what each source supports. Built from the existing provider log |
| Archive evidence kept | The report always discarded it as "not attributable" |
| Founders and staff numbers read from the website's structured data | Needed for leadership and overview |
| Contacts limited to shared mailboxes on the company's own domain | Named people's addresses are personal data |
| Failure reasons come from a fixed list | Raw errors can contain URLs with access keys |

## Files

- **Inspected:** the whole repository, listed in `PROJECT_AUDIT.md`.
- **Modified and added:** `git diff --stat d15b5db` gives the exact list.
- **Removed:** no files. Unused code was removed inside files; see `CODE_CLEANUP_REPORT.md`.
- **Dependencies added or removed:** none.
- **Database migrations:** none needed.
- **New outside services:** the public job-board APIs of Greenhouse, Lever and Ashby. Free, no key, approved 2026-12-15.

## Remaining blockers

1. **Test database:** a separate Neon branch as `TEST_DATABASE_URL`. The batch 2 locking change must pass there before release.
2. **Groq:** confirm the free allowance, or every report stays rule-based.
3. **Web search:** with Tavily and DuckDuckGo off there is no general search, so news, reviews and growth sections will often be empty.
4. **Accuracy:** needs a list of real companies with hand-checked facts.
5. **Production admin:** rotate the password if it ever used the default.

## Known limitations

- A company entered without a country and later with one is stored as two companies.
- Without a country, only the global GLEIF register is checked directly. National registers need a country.
- Reports finished before batch 7 keep their old layout. Research the company again to get the new sections.
- See `REQUIREMENTS_COVERAGE.md` for facts that are still not collected.
