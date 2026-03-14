"""Config flow — lets users set up MinFotboll via the HA UI."""
from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

import aiohttp
import voluptuous as vol
from bs4 import BeautifulSoup
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

from .const import (
    AUTH_BASE,
    CONF_PASSWORD,
    CONF_TEAM_HKEY,
    CONF_TEAM_ID,
    CONF_USERNAME,
    DOMAIN,
    FOGIS_BASE,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


async def _authenticate_and_fetch_teams(
    hass: HomeAssistant, username: str, password: str
) -> tuple[str | None, list[dict]]:
    """Authenticate and return (error_key_or_None, teams_list).

    Each team: {"id": lag_id, "name": name, "hkey": lag_hkey}
    """
    jar = aiohttp.CookieJar()
    async with aiohttp.ClientSession(
        cookie_jar=jar,
        headers={"User-Agent": USER_AGENT},
    ) as session:
        try:
            # --- Authenticate ---
            async with session.get(
                f"{FOGIS_BASE}/Start/Frameset",
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if not resp.ok:
                    return "cannot_connect", []
                html = await resp.text()
                login_url = str(resp.url)

            soup = BeautifulSoup(html, "html.parser")
            token_input = soup.find("input", {"name": "__RequestVerificationToken"})
            if not token_input:
                return "cannot_connect", []

            token = token_input["value"]
            form = soup.find("form")
            action = form["action"] if form else "/Account/Login"
            post_url = urljoin(login_url, action)

            async with session.post(
                post_url,
                data={
                    "Username": username,
                    "Password": password,
                    "__RequestVerificationToken": token,
                    "RememberMe": "false",
                },
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if not resp.ok:
                    return "invalid_auth", []
                final_url = str(resp.url)

            if "SignOut" in final_url or AUTH_BASE in final_url:
                return "invalid_auth", []

            # --- Fetch team list from competition categories ---
            async with session.get(
                f"{FOGIS_BASE}/Start/StartMeddelandeLista.aspx",
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if not resp.ok:
                    return None, []
                start_html = await resp.text()

            soup2 = BeautifulSoup(start_html, "html.parser")
            categories: list[tuple[str, str]] = []  # (cid, hkey)
            for a in soup2.find_all("a", href=True):
                m = re.search(r"TavlingskategoriID=(\d+).*?hkey=(-?\d+)", a["href"])
                if m:
                    cid, hkey = m.group(1), m.group(2)
                    if not any(c[0] == cid for c in categories):
                        categories.append((cid, hkey))

            seen: set[str] = set()
            teams: list[dict] = []

            for cid, hkey in categories:
                try:
                    # Get AnmaldaLag tab URL from TavlingskategoriUppgifter
                    uppg_url = (
                        f"{FOGIS_BASE}/Tavlingskategori/TavlingskategoriUppgifter.aspx"
                        f"?TavlingskategoriID={cid}&hkey={hkey}"
                    )
                    async with session.get(
                        uppg_url, timeout=aiohttp.ClientTimeout(total=10)
                    ) as r0:
                        if not r0.ok:
                            continue
                        uppg_html = await r0.text()
                        uppg_base = str(r0.url)

                    soup3 = BeautifulSoup(uppg_html, "html.parser")
                    anmald_url = None
                    for a in soup3.find_all("a", href=True):
                        if "TavlingskategoriAnmaldaLag" in a["href"]:
                            anmald_url = urljoin(uppg_base, a["href"])
                            break
                    if not anmald_url:
                        continue

                    async with session.get(
                        anmald_url, timeout=aiohttp.ClientTimeout(total=10)
                    ) as r1:
                        if not r1.ok:
                            continue
                        anmald_html = await r1.text()

                    soup4 = BeautifulSoup(anmald_html, "html.parser")
                    for a in soup4.find_all("a", href=True):
                        m2 = re.search(r"[Ll]agId=(\d+)", a["href"])
                        if m2:
                            lag_id = m2.group(1)
                            if lag_id not in seen:
                                seen.add(lag_id)
                                name = a.get_text(strip=True)
                                hm = re.search(r"hkey=(-?\d+)", a["href"])
                                lag_hkey = hm.group(1) if hm else ""
                                if name:
                                    teams.append({"id": lag_id, "name": name, "hkey": lag_hkey})
                except Exception:
                    continue

            return None, teams

        except aiohttp.ClientError:
            return "cannot_connect", []
        except Exception:
            _LOGGER.exception("Unexpected error during FOGIS credential test")
            return "unknown", []


class MinfotbollConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the MinFotboll config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._username: str = ""
        self._password: str = ""
        self._teams: list[dict] = []

    async def async_step_user(self, user_input: dict | None = None) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            username = user_input[CONF_USERNAME]
            password = user_input[CONF_PASSWORD]

            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()

            error_key, teams = await _authenticate_and_fetch_teams(
                self.hass, username, password
            )
            if error_key:
                errors["base"] = error_key
            else:
                self._username = username
                self._password = password
                self._teams = teams
                return await self.async_step_team()

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_team(self, user_input: dict | None = None) -> FlowResult:
        if user_input is not None:
            team_id = user_input[CONF_TEAM_ID]
            # Find hkey for selected team
            team_hkey = ""
            for t in self._teams:
                if t["id"] == team_id:
                    team_hkey = t.get("hkey", "")
                    break
            return self.async_create_entry(
                title=f"MinFotboll ({self._username})",
                data={
                    CONF_USERNAME: self._username,
                    CONF_PASSWORD: self._password,
                    CONF_TEAM_ID: team_id,
                    CONF_TEAM_HKEY: team_hkey,
                },
            )

        if self._teams:
            team_options = {t["id"]: f"{t['name']} (lagId={t['id']})" for t in self._teams}
            schema = vol.Schema({vol.Required(CONF_TEAM_ID): vol.In(team_options)})
        else:
            schema = vol.Schema({vol.Required(CONF_TEAM_ID): str})

        return self.async_show_form(step_id="team", data_schema=schema)
