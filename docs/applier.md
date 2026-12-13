# Applier: architecture contract

The tracker's new job: find fresh early-career AI/ML/DS roles in the UK, score the user's resumes against them, and apply on the user's behalf after a reviewed dry run.

## Shared pieces (do not change without agreement)
- `src/applier/models.py`: data shapes (Listing, JDProfile, ResumeProfile, MatchResult, FormQuestion).
- `src/applier/db.py`: `connect()` creates all applier tables on the tracker DB (Turso or SQLite).
- `src/applier/llm.py`: `chat()` / `chat_json()` with Gemini -> TokenRouter -> Groq fallback. `exclude=` picks a different provider for the second judge.

## Ownership (each manager edits only its own folder)
| Owner | Folder | Builds |
|---|---|---|
| A | `src/applier/search/`, dashboard listing pages | Tavily discovery on ATS domains (time_range=day) + verify posting date and pull JD via ATS APIs (Greenhouse, Lever, Ashby, Workable); Reed + Adzuna; dedupe by apply_url; gatekeeper rules (sponsorship, seniority, location); listing list + detail UI |
| B | `src/applier/match/` | Resume parser (PyMuPDF / python-docx + LLM schema, PII stripped), JD parser, judge (must-have 70 / nice 30, verbatim evidence or 0, two-provider agreement), chance rating |
| C | `src/applier/apply/` | Playwright visible-Chrome applier: dry run that stops before Submit and returns FormQuestions; submit after user review in the same session; answer memory (confirmed answers only; rtw/sponsorship/salary/eeo always reviewed); grounded writer for "why this company" |

## Rules
- User profile facts: UK Graduate Route visa valid to Feb 2028 (right to work now, no sponsorship needed now); 0-3 years experience; targets graduate/intern/associate/junior AI Engineer, ML Engineer, Data Scientist.
- Never automate LinkedIn or Indeed. Never solve or bypass CAPTCHAs: pause and hand the browser to the user.
- Never submit an application without explicit user confirmation of every assumed answer.
- Never send name, email, phone or address to an LLM.
- Tavily budget: <= 30 Tavily credits/day (free plan 1,000/month; search=1, extract=1 per 5 URLs; tracked in .cache/tavily_usage.json). Per run: 6 ATS searches + 6 UK-board searches + extract <=20 URLs (<=4). Boards are discovered through Tavily only (never fetched or auto-applied); non-ATS board links are stored as ats=other, gate review (manual apply).

## Interfaces between owners (A's UI calls these; integration happens after all three finish)
- B: `src/applier/match/__init__.py` exposes `parse_resumes(folder) -> list[ResumeProfile]` and `score_listing(listing_id) -> list[MatchResult]` (all resumes, best first).
- C: `src/applier/apply/__init__.py` exposes `dry_run(listing_id, resume_id) -> tuple[str, list[FormQuestion]]` (run_id, questions) and `submit(run_id, answers: dict[str, str]) -> str` (status). C also exposes `draft_answer(listing_id, question) -> str` for the writer.
- A shows MatchResult and FormQuestion data from the DB tables; until B/C exist it may use fixtures.
