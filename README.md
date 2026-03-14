# fogis-skill

OpenClaw skill + Home Assistant custom integration for [FOGIS](https://fogis.svenskfotboll.se) — the Swedish Football Association's club management system.

Fetches match schedules for teams you manage, exposed as HA sensors and an OpenClaw skill.

## What it does

- Authenticates with FOGIS Föreningsklient (OIDC form flow)
- Lists all teams the association manages (senior + youth, via the Ungdom menu)
- Fetches upcoming and recent match results per team
- Exposes data as Home Assistant sensors

## Project structure

```
fogis-skill/
├── skills/fogis/
│   ├── fogis.py         # Standalone scraper — run directly or via OpenClaw
│   └── SKILL.md         # OpenClaw skill metadata and prompt
└── homeassistant/custom_components/fogis/
    ├── __init__.py
    ├── manifest.json
    ├── const.py
    ├── coordinator.py   # Async aiohttp DataUpdateCoordinator (60 min refresh)
    ├── config_flow.py   # 2-step UI: credentials → team picker
    ├── sensor.py        # 3 sensor entities
    └── translations/
        └── en.json
```

## Sensors

| Entity | State | Attributes |
|--------|-------|------------|
| `sensor.next_match` | Days until next match, or `"Idag"` | Full match dict (home/away, time, venue) |
| `sensor.recent_result` | Latest result as `"2-1"` | Full match dict |
| `sensor.upcoming_matches` | Count (measurement) | `{matches: [...]}` |

## OpenClaw skill

```bash
# List all teams (no FOGIS_TEAM_ID set)
FOGIS_USERNAME=you FOGIS_PASSWORD=secret python3 skills/fogis/fogis.py

# Fetch schedule for a specific team
FOGIS_USERNAME=you FOGIS_PASSWORD=secret FOGIS_TEAM_ID=137693 python3 skills/fogis/fogis.py

# Skip team discovery (faster) by providing the hkey directly
FOGIS_USERNAME=you FOGIS_PASSWORD=secret \
  FOGIS_TEAM_ID=137693 FOGIS_TEAM_HKEY=-1363608883 \
  python3 skills/fogis/fogis.py
```

### Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `FOGIS_USERNAME` | yes | FOGIS login username |
| `FOGIS_PASSWORD` | yes | FOGIS login password |
| `FOGIS_TEAM_ID` | no | `lagId` for the team to track. If omitted, prints team list and exits |
| `FOGIS_TEAM_HKEY` | no | HMAC key for the team page (speeds up startup, avoids team discovery) |

### Output JSON

```json
{
  "team": {"id": "137693", "name": "IFK Viksjö"},
  "upcoming_matches": [
    {
      "date": "2026-04-06",
      "time": "16:00",
      "home_team": "IFK Viksjö",
      "away_team": "Storskogens SK",
      "venue": "",
      "competition": "",
      "is_home": true,
      "match_no": "150004004",
      "round": "1"
    }
  ],
  "recent_matches": [
    {
      "date": "2025-10-17",
      "home_team": "IFK Viksjö",
      "away_team": "Motståndare FC",
      "result": "2-1",
      "is_home": true,
      "match_no": "...",
      "round": "6"
    }
  ],
  "series": []
}
```

## Home Assistant installation

1. Copy `homeassistant/custom_components/fogis/` to your HA `config/custom_components/fogis/`
2. Restart Home Assistant
3. Go to **Settings → Devices & Services → Add Integration → MinFotboll**
4. Enter your FOGIS credentials
5. Pick your team from the dropdown (populated from your association's team list)

### Dependencies

```
pip install requests beautifulsoup4
```

The HA integration uses `aiohttp` (built into HA) and `beautifulsoup4` (listed in `manifest.json`).

## How FOGIS navigation works

The Föreningsklient uses an old ASP.NET WebForms architecture with HMAC-signed URLs (`hkey` parameter). All page navigation requires valid `hkey` values — these are computed server-side and must be discovered by following links, not guessed.

Key URL patterns discovered:
- `Start/StartMeddelandeLista.aspx` — start page with left-menu category list
- POST with `FogisMenyTavlingskategorier1$rblSeniorUngdom=2` to switch to youth view
- `Tavlingskategori/TavlingskategoriUppgifter.aspx?TavlingskategoriID=<id>&hkey=<hkey>` → navigate to `AnmaldaLag` tab to get `lagId`s
- `Lag/LagUppgifter.aspx?lagId=<id>&hkey=<hkey>` → navigate to `Matcher` tab
- `Lag/LagMatcher.aspx?lagId=<id>&hkey=<hkey>` — actual match schedule

## Notes

- **League tables** are not exposed in the Föreningsklient — no table sensor is provided
- Youth teams require switching to the Ungdom view via a POST to the start page; the team discovery handles this automatically
- `hkey` values appear to be static per entity (not session-dependent) but are discovered dynamically to be safe
- The club IFK Viksjö manages both senior teams (Div 5, Stockholmsserien) and youth teams (P11 in groups 1B, 2B, 4A for the 2026 season)

## Related projects

- [vklass-skill](https://github.com/Hacking-Robots-and-Beer/vklass-skill) — same pattern for Swedish school system
