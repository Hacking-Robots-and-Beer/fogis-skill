"""Data coordinator — authenticates with FOGIS and refreshes every 60 min."""
from __future__ import annotations

import logging
import re
from datetime import timedelta
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import AUTH_BASE, DOMAIN, FOGIS_BASE, UPDATE_INTERVAL_MINUTES, USER_AGENT

_LOGGER = logging.getLogger(__name__)


class FogisCoordinator(DataUpdateCoordinator):
    """Fetches and caches FOGIS data for a team."""

    def __init__(
        self,
        hass: HomeAssistant,
        username: str,
        password: str,
        team_id: str,
        team_hkey: str = "",
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=UPDATE_INTERVAL_MINUTES),
        )
        self._username = username
        self._password = password
        self._team_id = team_id
        self._team_hkey = team_hkey

    async def _async_update_data(self) -> dict:
        """Fetch fresh data from FOGIS. Called by the coordinator framework."""
        jar = aiohttp.CookieJar()
        connector = aiohttp.TCPConnector(ssl=True)
        async with aiohttp.ClientSession(
            cookie_jar=jar,
            connector=connector,
            headers={"User-Agent": USER_AGENT},
        ) as session:
            try:
                await self._authenticate(session)
                team_name, matches = await self._fetch_team_and_matches(session)
            except aiohttp.ClientError as err:
                raise UpdateFailed(f"Network error: {err}") from err
            except ValueError as err:
                raise UpdateFailed(str(err)) from err

        return {
            "team": {"id": self._team_id, "name": team_name},
            "upcoming_matches": matches["upcoming"],
            "recent_matches": matches["recent"],
            "series": [],  # Table not exposed in FOGIS Föreningsklient
        }

    # ------------------------------------------------------------------ auth

    async def _authenticate(self, session: aiohttp.ClientSession) -> None:
        """Authenticate via FOGIS OIDC form flow (Username/Password fields)."""
        async with session.get(
            f"{FOGIS_BASE}/Start/Frameset",
            allow_redirects=True,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            resp.raise_for_status()
            html = await resp.text()
            login_url = str(resp.url)

        soup = BeautifulSoup(html, "html.parser")
        token_input = soup.find("input", {"name": "__RequestVerificationToken"})
        if not token_input:
            raise ValueError("Could not find login form on FOGIS start page")

        token = token_input["value"]
        form = soup.find("form")
        action = form["action"] if form else "/Account/Login"
        post_url = urljoin(login_url, action)

        async with session.post(
            post_url,
            data={
                "Username": self._username,
                "Password": self._password,
                "__RequestVerificationToken": token,
                "RememberMe": "false",
            },
            allow_redirects=True,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            resp.raise_for_status()
            final_url = str(resp.url)

        if "SignOut" in final_url or AUTH_BASE in final_url:
            raise ValueError("FOGIS authentication failed. Check your credentials.")

    # --------------------------------------------------------------- fetchers

    async def _fetch_team_and_matches(
        self, session: aiohttp.ClientSession
    ) -> tuple[str, dict]:
        """Navigate LagUppgifter → LagMatcher tab and return (team_name, matches)."""
        uppg_url = f"{FOGIS_BASE}/Lag/LagUppgifter.aspx?lagId={self._team_id}"
        if self._team_hkey:
            uppg_url += f"&hkey={self._team_hkey}"

        async with session.get(
            uppg_url, timeout=aiohttp.ClientTimeout(total=15)
        ) as resp:
            resp.raise_for_status()
            html = await resp.text()
            base_url = str(resp.url)

        soup = BeautifulSoup(html, "html.parser")

        # Extract team name from h1/h2 heading
        team_name = self._team_id
        for tag in soup.find_all(["h1", "h2", "h3"]):
            text = tag.get_text(strip=True)
            if text and len(text) > 2 and "FOGIS" not in text:
                team_name = re.sub(r"^Lag\s*[-–]\s*", "", text).strip()
                if team_name:
                    break

        # Find LagMatcher tab URL
        matcher_url = None
        for a in soup.find_all("a", href=True):
            if "LagMatcher" in a["href"]:
                matcher_url = urljoin(base_url, a["href"])
                break

        if not matcher_url:
            raise ValueError(f"Could not find LagMatcher tab for lagId={self._team_id}")

        # Fetch LagMatcher
        async with session.get(
            matcher_url, timeout=aiohttp.ClientTimeout(total=15)
        ) as resp:
            resp.raise_for_status()
            html2 = await resp.text()

        matches = self._parse_matches(html2, team_name)
        return team_name, matches

    def _parse_matches(self, html: str, team_name: str) -> dict:
        """Parse LagMatcher HTML into upcoming/recent match lists."""
        soup = BeautifulSoup(html, "html.parser")
        upcoming: list[dict] = []
        recent: list[dict] = []

        for tbl in soup.find_all("table"):
            rows = tbl.find_all("tr")
            if len(rows) < 3:
                continue

            headers = [th.get_text(strip=True).lower() for th in rows[0].find_all(["th", "td"])]

            def col(names):
                for n in names:
                    for i, h in enumerate(headers):
                        if n in h:
                            return i
                return None

            home_col = col(["hemmalag", "hemma"])
            away_col = col(["bortalag", "borta"])
            if home_col is None or away_col is None:
                continue

            match_nr_col = col(["matchnr"])
            round_col = col(["omg"])
            date_col = col(["datum"])
            result_col = col(["resultat"])

            for row in rows[1:]:
                cells = [td.get_text(strip=True) for td in row.find_all(["td", "th"])]
                if not cells or not any(cells):
                    continue

                def get(idx):
                    if idx is not None and idx < len(cells):
                        return cells[idx]
                    return ""

                home = get(home_col)
                away = get(away_col)
                if not home and not away:
                    continue

                date_time = get(date_col)
                parts = date_time.strip().split(" ", 1)
                date_part = parts[0] if parts else ""
                time_part = parts[1] if len(parts) > 1 else ""

                result = get(result_col)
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
                        "match_no": get(match_nr_col),
                        "round": get(round_col),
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
                        "match_no": get(match_nr_col),
                        "round": get(round_col),
                    })

            if upcoming or recent:
                break

        return {"upcoming": upcoming, "recent": recent}
