# Labor Law Posting Intelligence (Claude + Tavily)

Build Day demo: Claude Community x Tavily, Orange County, Dec 12 2026. Track: Main Street (staying compliant).

Small employers must display dozens of federal, state and local labor law posters. Agencies move, rename and
silently replace those files, so old links break and outdated posters stay on the wall. This app keeps an
internal database of required postings with **official sources only**. Tavily watches the live agency sites
and Claude reasons about what changed. A human approves everything before employers see it.

## Run it (Windows)
1. Double-click `run.bat`.
2. On the first run, Notepad opens `.env`. Paste your `TAVILY_API_KEY` and `ANTHROPIC_API_KEY`, then save and close Notepad.
3. Double-click `run.bat` again. The app opens at http://localhost:8501.

## Demo script (about 3 minutes)
1. **Research portal → Health board:** Jurisdictions = California → **Run link health check**. The 2022 `dfeh.ca.gov` links fail: DFEH is now the Civil Rights Department.
2. Pick **[US-CA] Workplace Discrimination and Harassment** → **Run recovery on this link**. The recovery log shows Tavily Map → official-domain Search → lead Search → Wayback → Claude scoring. It ends as *Auto-updated, pending QC* on `calcivilrights.ca.gov`.
3. Pick **[US-VA] Virginia Non-Compete** (no link on file) → recover → it lands in the **Human action queue** with the agency contact.
4. **QC queue** → posting **[US-CA] Minimum Wage** → **Check for new version**. The app archives the 2022 poster, finds the current one on `dir.ca.gov`, and Claude compares the two clause by clause. An AI review runs, then you tick the checklist and approve.
5. Switch to **Customer portal**: Aliso Viejo, 92656, 15 employees, restaurant. It shows Required, Conditional and Optional postings (Prop 65 is flagged for restaurants), poster detail with version history, and **Ask a question** with citations.
6. The sidebar shows every Tavily and Claude call live. The full list is under *Agent activity log*.

## How Claude and Tavily are used
| Job | Tavily | Claude |
|---|---|---|
| Link recovery | `map` the agency site, `search` with `include_domains` set to approved agency domains, open `search` for leads, `extract` candidates | Haiku scores each candidate against the old file |
| Change detection | `search` official domains for a newer edition, `extract` when a PDF can't be read | Sonnet compares clause by clause, classifies, sets M/Non and explains; a second independent Haiku pass reviews it |
| Applicability rules | official-domain `search` | drafts the rule from official text only; a person approves it |
| Q&A | `research` (official sources only), falling back to `search` | answers from approved records first, then from live official sources (labelled as such) |

Fingerprint checks use direct HTTP, with no Tavily credits. Third-party pages are used only as leads and are never stored as a source.

## Running tests
```
pip install -r requirements-dev.txt
pytest
```
The tests use a temporary database and fake Claude and HTTP calls, so they need no API keys and spend no credits.

If you already have a database from an earlier version, press **Reset demo data (re-import seed files)** once so city postings get their conditions and COVID-era postings are marked discontinued.

## Not in today's demo (what's next)
Login, email alerts, every other jurisdiction, scheduled monitoring (weekly, plus daily from Nov to Jan and Jun to Jul), Spanish and French interface, and acknowledgment tracking.

This is general information, not legal advice. Confirm with qualified counsel for your situation.
