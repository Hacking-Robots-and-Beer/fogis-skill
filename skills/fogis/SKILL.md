---
name: fogis
description: Fetch upcoming match schedule and league table for your football team from FOGIS.
metadata: {"openclaw":{"emoji":"⚽","requires":{"bins":["python3"],"env":["FOGIS_USERNAME","FOGIS_PASSWORD","FOGIS_TEAM_ID"]}}}
---

## What it does

Authenticates with the FOGIS Swedish football system (https://fogis.svenskfotboll.se) and returns:
- Upcoming match schedule for your team
- Recent match results
- League table position (if FOGIS_SERIES_IDS is set)

Data is fetched live on every invocation. Nothing is cached.

## Inputs

| Source | Name | Required | Description |
|--------|------|----------|-------------|
| env | `FOGIS_USERNAME` | yes | FOGIS login username |
| env | `FOGIS_PASSWORD` | yes | FOGIS login password |
| env | `FOGIS_TEAM_ID` | no | Team ID — if not set, prints available teams and exits |
| env | `FOGIS_SERIES_IDS` | no | Comma-separated series IDs for league table data |

## Workflow

1. **Verify env vars** — check that `FOGIS_USERNAME` and `FOGIS_PASSWORD` are set. If missing, abort with:
   > "FOGIS credentials not configured. Please set FOGIS_USERNAME and FOGIS_PASSWORD environment variables."

2. **Run scraper** — find this skill's directory and execute:
   ```bash
   python3 "$SKILL_DIR/fogis.py"
   ```
   Credentials are picked up automatically from the environment.

3. **If no FOGIS_TEAM_ID** — the script prints a team list:
   ```json
   {"teams": [{"id": "12345", "name": "Team Name"}]}
   ```
   Ask the user which team they want, then re-run with `FOGIS_TEAM_ID` set.

4. **Parse JSON output** — the script prints a single JSON object to stdout:
   ```json
   {
     "team": {"id": "...", "name": "..."},
     "upcoming_matches": [{"date","time","home_team","away_team","venue","competition","is_home"}],
     "recent_matches": [{"date","home_team","away_team","result","is_home"}],
     "series": [{"name","table":[{"pos","team","played","wins","draws","losses","goals_for","goals_against","points"}]}]
   }
   ```
   If the top-level key is `"error"`, treat it as a failure.

5. **Format summary** — present the data as a human-readable summary (see Output format).

## Output format

```
⚽ FOGIS — [Team Name]

📅 Upcoming matches:
    2026-03-15 15:00  [Team] vs [Opponent] @ [Venue]  ([Competition])
    ...

📊 Recent results:
    2026-03-08  [Team] 2–1 [Opponent]
    ...

🏆 League table — [Series Name]:
    1. [Team A]  10pts  5W 1D 0L  (12–3)
    2. [Team B]   8pts  ...
    ...
```

- Sort upcoming matches by date ascending.
- Bold or highlight the user's team in the table.
- If no upcoming matches, write "No upcoming matches scheduled."
- If no series table, omit the table section.

## Guardrails

- **Read-only** — this skill never modifies any data in FOGIS.
- **No credential leakage** — never echo, log, or include credentials in the chat summary.
- **No fabrication** — if a field is missing or empty, say so. Never invent match data.

## Failure handling

| Scenario | Action |
|----------|--------|
| Missing env vars | Abort before running the script; show the message from step 1 |
| Auth failure | Show the raw error and advise: "Check your FOGIS_USERNAME and FOGIS_PASSWORD." |
| `python3` not found | Advise: "python3 is required. Install it with your package manager." |
| Missing Python deps | The script self-reports: "Run: pip install requests beautifulsoup4" |
| Empty team list | Report: "Authenticated successfully but found no teams in the account." |
| Any other exception | Show the error text verbatim; do not retry automatically. |
