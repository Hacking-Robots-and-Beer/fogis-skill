"""Sensor platform — 4 entities for a football team."""
from __future__ import annotations

from datetime import date, datetime

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import FogisCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: FogisCoordinator = hass.data[DOMAIN][entry.entry_id]
    team = (coordinator.data or {}).get("team", {})
    team_id = team.get("id", entry.entry_id)
    team_name = team.get("name", team_id)

    async_add_entities(
        [
            NextMatchSensor(coordinator, team_id, team_name),
            RecentResultSensor(coordinator, team_id, team_name),
            UpcomingCountSensor(coordinator, team_id, team_name),
        ],
        update_before_add=True,
    )


class _FogisBaseSensor(CoordinatorEntity[FogisCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: FogisCoordinator, team_id: str, team_name: str) -> None:
        super().__init__(coordinator)
        self._team_id = team_id
        self._team_name = team_name

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._team_id)},
            "name": f"MinFotboll — {self._team_name}",
            "manufacturer": "FOGIS",
        }

    def _data(self) -> dict:
        return self.coordinator.data or {}


class NextMatchSensor(_FogisBaseSensor):
    """Days until next match, or 'Idag'."""

    @property
    def unique_id(self) -> str:
        return f"minfotboll_{self._team_id}_next_match"

    @property
    def name(self) -> str:
        return "Next match"

    @property
    def icon(self) -> str:
        return "mdi:soccer"

    @property
    def native_value(self) -> int | str | None:
        upcoming = self._data().get("upcoming_matches", [])
        if not upcoming:
            return None
        match = upcoming[0]
        date_str = match.get("date", "")
        try:
            match_date = _parse_date(date_str)
            delta = (match_date - date.today()).days
            return "Idag" if delta == 0 else delta
        except Exception:
            return date_str or None

    @property
    def extra_state_attributes(self) -> dict:
        upcoming = self._data().get("upcoming_matches", [])
        return upcoming[0] if upcoming else {}


class RecentResultSensor(_FogisBaseSensor):
    """Most recent match result as 'X-Y' string."""

    @property
    def unique_id(self) -> str:
        return f"minfotboll_{self._team_id}_recent_result"

    @property
    def name(self) -> str:
        return "Recent result"

    @property
    def icon(self) -> str:
        return "mdi:scoreboard"

    @property
    def native_value(self) -> str | None:
        recent = self._data().get("recent_matches", [])
        if not recent:
            return None
        return recent[-1].get("result") or None

    @property
    def extra_state_attributes(self) -> dict:
        recent = self._data().get("recent_matches", [])
        return recent[-1] if recent else {}


class UpcomingCountSensor(_FogisBaseSensor):
    """Number of upcoming scheduled matches."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "matches"

    @property
    def unique_id(self) -> str:
        return f"minfotboll_{self._team_id}_upcoming_count"

    @property
    def name(self) -> str:
        return "Upcoming matches"

    @property
    def icon(self) -> str:
        return "mdi:calendar-check"

    @property
    def native_value(self) -> int:
        return len(self._data().get("upcoming_matches", []))

    @property
    def extra_state_attributes(self) -> dict:
        return {"matches": self._data().get("upcoming_matches", [])}


class TablePositionSensor(_FogisBaseSensor):
    """League table position (integer) for the first configured series."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return f"minfotboll_{self._team_id}_table_position"

    @property
    def name(self) -> str:
        return "Table position"

    @property
    def icon(self) -> str:
        return "mdi:trophy"

    @property
    def native_value(self) -> int | None:
        series_list = self._data().get("series", [])
        if not series_list:
            return None
        table = series_list[0].get("table", [])
        team_name = self._data().get("team", {}).get("name", "").lower()
        for row in table:
            if team_name and team_name in row.get("team", "").lower():
                try:
                    return int(row["pos"])
                except (ValueError, KeyError):
                    pass
        # Fallback: return first position
        if table:
            try:
                return int(table[0]["pos"])
            except (ValueError, KeyError):
                pass
        return None

    @property
    def extra_state_attributes(self) -> dict:
        series_list = self._data().get("series", [])
        if not series_list:
            return {}
        series = series_list[0]
        table = series.get("table", [])
        team_name = self._data().get("team", {}).get("name", "").lower()
        for row in table:
            if team_name and team_name in row.get("team", "").lower():
                return {**row, "series_name": series.get("name", "")}
        return {"series_name": series.get("name", "")}


def _parse_date(date_str: str) -> date:
    """Try common Swedish date formats."""
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%Y%m%d"):
        try:
            return datetime.strptime(date_str.strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Cannot parse date: {date_str!r}")
