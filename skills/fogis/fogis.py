#!/usr/bin/env python3
"""
FOGIS scraper — fetches match schedule for your football team.

Usage:
    python fogis.py

Credentials are read from env vars FOGIS_USERNAME / FOGIS_PASSWORD.
Optional: FOGIS_TEAM_ID (lagId, e.g. 137693). If not set, prints team list and exits.
"""

import json
import os
import re
import sys
from urllib.parse import parse_qs, urljoin, urlparse

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError as e:
    print(json.dumps({"error": f"Missing dependency: {e}. Run: pip install requests beautifulsoup4"}))
    sys.exit(1)

FOGIS_BASE = "https://fogis.svenskfotboll.se/Fogisforeningklient"
AUTH_BASE = "https://auth.fogis.se"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def authenticate(session: requests.Session, username: str, password: str) -> None:
    """Authenticate via FOGIS OIDC form flow."""
    resp = session.get(f"{FOGIS_BASE}/Start/Frameset", timeout=15, allow_redirects=True)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    token_input = soup.find("input", {"name": "__RequestVerificationToken"})
    if not token_input:
        raise ValueError("Could not find login form on FOGIS start page")

    token = token_input["value"]
    form = soup.find("form")
    action = form["action"] if form else "/Account/Login"
    post_url = f"{AUTH_BASE}{action}" if action.startswith("/") else action

    resp2 = session.post(
        post_url,
        data={
            "Username": username,
            "Password": password,
            "__RequestVerificationToken": token,
            "RememberMe": "false",
        },
        allow_redirects=True,
        timeout=15,
    )
    resp2.raise_for_status()

    # Check we landed back on Föreningsklient (not on auth or signout)
    if "SignOut" in resp2.url or AUTH_BASE in resp2.url:
        raise ValueError("Authentication failed — check your FOGIS credentials")


def fetch_teams(session: requests.Session) -> list[dict]:
    """
    List all teams the association manages, with their lagId.
    Walks each competition category from the start page and collects unique lagIds.
    """
    # Get competition categories from start page left menu
    resp = session.get(f"{FOGIS_BASE}/Start/StartMeddelandeLista.aspx", timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    category_ids: list[str] = []
    category_hkeys: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        m = re.search(r"TavlingskategoriID=(\d+).*?hkey=(-?\d+)", a["href"])
        if m:
            cid, hkey = m.group(1), m.group(2)
            if cid not in category_ids:
                category_ids.append(cid)
                category_hkeys[cid] = hkey

    # For each category, fetch team list
    seen_lag_ids: set[str] = set()
    teams: list[dict] = []

    for cid in category_ids:
        hkey = category_hkeys.get(cid, "")
        try:
            # Step 1: fetch TavlingskategoriUppgifter to get AnmaldaLag tab URL (with its hkey)
            uppg_url = (
                f"{FOGIS_BASE}/Tavlingskategori/TavlingskategoriUppgifter.aspx"
                f"?TavlingskategoriID={cid}&hkey={hkey}"
            )
            r0 = session.get(uppg_url, timeout=10)
            if not r0.ok:
                continue
            soup0 = BeautifulSoup(r0.text, "html.parser")
            anmald_url = None
            for a in soup0.find_all("a", href=True):
                if "TavlingskategoriAnmaldaLag" in a["href"]:
                    anmald_url = urljoin(r0.url, a["href"])
                    break
            if not anmald_url:
                continue

            # Step 2: fetch AnmaldaLag to collect lagIds
            r = session.get(anmald_url, timeout=10)
            if not r.ok:
                continue
            soup2 = BeautifulSoup(r.text, "html.parser")
            for a in soup2.find_all("a", href=True):
                m2 = re.search(r"[Ll]agId=(\d+)", a["href"])
                if m2:
                    lag_id = m2.group(1)
                    if lag_id not in seen_lag_ids:
                        seen_lag_ids.add(lag_id)
                        name = a.get_text(strip=True)
                        # Extract hkey from the LagUppgifter link
                        hm = re.search(r"hkey=(-?\d+)", a["href"])
                        lag_hkey = hm.group(1) if hm else ""
                        if name:
                            teams.append({"id": lag_id, "name": name, "hkey": lag_hkey})
        except Exception:
            continue

    return teams


def fetch_matches(session: requests.Session, lag_id: str, lag_hkey: str = "") -> dict:
    """Fetch matches for a team (lagId). Returns upcoming and recent matches."""
    # Step 1: fetch LagUppgifter to get the LagMatcher tab URL (with its hkey)
    uppg_url = f"{FOGIS_BASE}/Lag/LagUppgifter.aspx?lagId={lag_id}"
    if lag_hkey:
        uppg_url += f"&hkey={lag_hkey}"
    r0 = session.get(uppg_url, timeout=15)
    r0.raise_for_status()

    soup0 = BeautifulSoup(r0.text, "html.parser")
    matcher_url = None
    for a in soup0.find_all("a", href=True):
        if "LagMatcher" in a["href"]:
            matcher_url = urljoin(r0.url, a["href"])
            break

    if not matcher_url:
        raise ValueError(f"Could not find LagMatcher tab for lagId={lag_id}")

    # Step 2: fetch LagMatcher
    resp = session.get(matcher_url, timeout=15)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    # Find team name from LagUppgifter link or page title
    team_name = _find_team_name(soup, lag_id)

    upcoming: list[dict] = []
    recent: list[dict] = []

    for tbl in soup.find_all("table"):
        rows = tbl.find_all("tr")
        if len(rows) < 3:
            continue

        # Detect columns from header row
        header = rows[0]
        headers = [th.get_text(strip=True).lower() for th in header.find_all(["th", "td"])]

        def col(names):
            for n in names:
                for i, h in enumerate(headers):
                    if n in h:
                        return i
            return None

        match_nr_col = col(["matchnr"])
        round_col = col(["omg"])
        home_col = col(["hemmalag", "hemma"])
        away_col = col(["bortalag", "borta"])
        date_col = col(["datum"])
        result_col = col(["resultat"])

        if home_col is None or away_col is None:
            continue  # wrong table

        for row in rows[1:]:
            cells = [td.get_text(strip=True) for td in row.find_all(["td", "th"])]
            if not cells or not any(cells):
                continue

            def get(idx):
                if idx is not None and idx < len(cells):
                    return cells[idx]
                return ""

            date_time = get(date_col)
            date_part, time_part = _split_datetime(date_time)
            home = get(home_col)
            away = get(away_col)
            result = get(result_col)
            match_no = get(match_nr_col)
            round_no = get(round_col)

            if not home and not away:
                continue

            is_home = bool(team_name and (
                team_name.lower() in home.lower() or home.lower() in team_name.lower()
            ))

            if result:
                recent.append({
                    "date": date_part,
                    "home_team": home,
                    "away_team": away,
                    "result": result,
                    "is_home": is_home,
                    "match_no": match_no,
                    "round": round_no,
                })
            else:
                upcoming.append({
                    "date": date_part,
                    "time": time_part,
                    "home_team": home,
                    "away_team": away,
                    "venue": "",
                    "competition": "",
                    "is_home": is_home,
                    "match_no": match_no,
                    "round": round_no,
                })

        if upcoming or recent:
            break  # found the right table

    return {"team_name": team_name, "upcoming": upcoming, "recent": recent}


def _find_team_name(soup: BeautifulSoup, lag_id: str) -> str:
    """Try to find team name from page content."""
    # Look for h1/h2 heading — FOGIS renders "Lag - IFK Viksjö" style titles
    for tag in soup.find_all(["h1", "h2", "h3"]):
        text = tag.get_text(strip=True)
        if text and len(text) > 2 and text not in ("FOGIS föreningsklient",):
            # Strip common prefixes like "Lag -", "Lag- "
            text = re.sub(r"^Lag\s*[-–]\s*", "", text).strip()
            if text:
                return text

    return lag_id


def _split_datetime(dt: str) -> tuple[str, str]:
    """Split '2026-04-06 16:00' into ('2026-04-06', '16:00')."""
    parts = dt.strip().split(" ", 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    return dt, ""


def main():
    username = os.environ.get("FOGIS_USERNAME", "")
    password = os.environ.get("FOGIS_PASSWORD", "")
    lag_id = os.environ.get("FOGIS_TEAM_ID", "")
    lag_hkey = os.environ.get("FOGIS_TEAM_HKEY", "")

    if not username or not password:
        print(json.dumps({
            "error": "Missing credentials. Set FOGIS_USERNAME and FOGIS_PASSWORD environment variables."
        }))
        sys.exit(1)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    try:
        authenticate(session, username, password)
    except Exception as e:
        print(json.dumps({"error": f"Authentication failed: {e}"}))
        sys.exit(1)

    if not lag_id:
        try:
            teams = fetch_teams(session)
        except Exception as e:
            print(json.dumps({"error": f"Failed to fetch teams: {e}"}))
            sys.exit(1)
        print(json.dumps({"teams": teams}, ensure_ascii=False, indent=2))
        return

    # If hkey not provided, discover it from teams list
    if not lag_hkey:
        try:
            teams = fetch_teams(session)
            for t in teams:
                if t["id"] == lag_id:
                    lag_hkey = t.get("hkey", "")
                    break
        except Exception:
            pass  # proceed without hkey — fetch_matches will still try

    try:
        data = fetch_matches(session, lag_id, lag_hkey)
    except Exception as e:
        print(json.dumps({"error": f"Failed to fetch matches: {e}"}))
        sys.exit(1)

    result = {
        "team": {"id": lag_id, "name": data["team_name"]},
        "upcoming_matches": data["upcoming"],
        "recent_matches": data["recent"],
        "series": [],  # Table not available in FOGIS Föreningsklient
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
