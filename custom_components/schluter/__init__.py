"""The schluter integration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, timedelta
import logging
import math
from typing import Any

from aiohttp.client_exceptions import ClientConnectorError
from aioschluter import (
    ApiError,
    InvalidSessionIdError,
    InvalidUserPasswordError,
    SchluterApi,
    Thermostat,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.core_config import Config
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN, ENERGY_UPDATE_INTERVAL, UPDATE_INTERVAL
from .push import SchluterPushClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SENSOR,
]


async def async_setup(hass: HomeAssistant, config: Config) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    username: str = entry.data[CONF_USERNAME]
    password: str = entry.data[CONF_PASSWORD]

    websession = async_get_clientsession(hass)
    api = SchluterApi(websession)

    coordinator = SchluterDataUpdateCoordinator(hass, api, username, password)
    await coordinator.async_config_entry_first_refresh()
    SchluterPushClient(hass, websession, coordinator).start(entry)

    # A failure here (for example the energy endpoint being down) must not
    # stop the thermostat from loading; the energy sensors just show
    # unavailable until a later refresh works.
    energy_coordinator = SchluterEnergyUsageCoordinator(hass, api, coordinator)
    await energy_coordinator.async_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = SchluterData(
        api=api,
        coordinator=coordinator,
        energy_coordinator=energy_coordinator,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


class SchluterDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(
        self,
        hass: HomeAssistant,
        api: SchluterApi,
        username: str,
        password: str,
    ) -> None:
        self._username = username
        self._password = password
        self._api = api
        self._sessionid: str | None = None

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=UPDATE_INTERVAL),
        )

    @property
    def api_sessionid(self) -> str | None:
        """The session ID the API is currently using."""
        return self._api.sessionid

    @callback
    def async_apply_push(self, thermostat: Thermostat) -> None:
        """Merge one thermostat pushed by the cloud into the current data."""
        if not self.data:
            return
        serial = thermostat.serial_number
        if serial not in self.data:
            self.hass.async_create_task(self.async_request_refresh())
            return
        _LOGGER.debug("Push update received for %s", serial)
        data = dict(self.data)
        data[serial] = thermostat
        # Unlike async_set_updated_data this keeps the polling schedule.
        self.data = data
        self.async_update_listeners()

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            async with asyncio.timeout(10):
                if self._sessionid is None:
                    self._sessionid = await self._api.async_get_sessionid(
                        self._username,
                        self._password,
                    )

                # aioschluter 0.2.0 stamps the session with a timezone-aware
                # time, so compare it with an aware "now".
                session_timestamp = self._api.sessionid_timestamp
                if (
                    session_timestamp is None
                    or dt_util.as_utc(session_timestamp + timedelta(days=1))
                    <= dt_util.utcnow()
                ):
                    self._sessionid = await self._api.async_get_sessionid(
                        self._username,
                        self._password,
                    )

                return await self._api.async_get_current_thermostats(self._sessionid)

        except InvalidSessionIdError:
            try:
                self._sessionid = await self._api.async_get_sessionid(
                    self._username,
                    self._password,
                )
                return await self._api.async_get_current_thermostats(self._sessionid)

            except InvalidUserPasswordError as err:
                raise ConfigEntryAuthFailed from err

            except (ApiError, ClientConnectorError) as err:
                raise UpdateFailed(err) from err

        except InvalidUserPasswordError as err:
            raise ConfigEntryAuthFailed from err

        except (ApiError, ClientConnectorError) as err:
            raise UpdateFailed(err) from err


@dataclass(frozen=True)
class SchluterEnergyTotals:
    """Energy used (kWh) as recorded by the Schluter cloud."""

    today: float
    last_7_days: float
    last_30_days: float


class SchluterEnergyUsageCoordinator(
    DataUpdateCoordinator[dict[str, SchluterEnergyTotals | None]]
):
    """Read the cloud's recorded energy usage, separately from polling."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: SchluterApi,
        thermostat_coordinator: SchluterDataUpdateCoordinator,
    ) -> None:
        self._api = api
        self._thermostat_coordinator = thermostat_coordinator
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_energy_usage",
            update_interval=ENERGY_UPDATE_INTERVAL,
        )

    async def _async_update_data(self) -> dict[str, SchluterEnergyTotals | None]:
        thermostats = self._thermostat_coordinator.data
        session_id = self._thermostat_coordinator.api_sessionid
        if not thermostats or session_id is None:
            raise UpdateFailed("Thermostat data is not available for energy usage")

        day = dt_util.now().date()
        try:
            async with asyncio.timeout(15):
                return await self._async_fetch(session_id, thermostats, day)
        except InvalidSessionIdError:
            # Let the thermostat coordinator log in again, then retry once.
            await self._thermostat_coordinator.async_request_refresh()
            session_id = self._thermostat_coordinator.api_sessionid
            if session_id is None:
                raise UpdateFailed("Unable to renew the session for energy usage")
            try:
                async with asyncio.timeout(15):
                    return await self._async_fetch(session_id, thermostats, day)
            except InvalidSessionIdError as err:
                raise UpdateFailed(
                    "Cloud rejected energy usage after session renewal"
                ) from err
            except (ApiError, ClientConnectorError, TimeoutError) as err:
                raise UpdateFailed(err) from err
        except (ApiError, ClientConnectorError, TimeoutError) as err:
            raise UpdateFailed(err) from err

    async def _async_fetch(
        self,
        session_id: str,
        thermostats: dict[str, Thermostat],
        day: date,
    ) -> dict[str, SchluterEnergyTotals | None]:
        ids = list(thermostats)
        results = await asyncio.gather(
            *(
                self._api.async_get_energy_usage(
                    session_id,
                    thermostats[thermostat_id].serial_number,
                    day,
                    history_days=29,
                )
                for thermostat_id in ids
            )
        )
        usage: dict[str, SchluterEnergyTotals | None] = {}
        for thermostat_id, records in zip(ids, results, strict=True):
            totals = self._totals(records)
            usage[thermostat_id] = totals
            _LOGGER.debug(
                "Energy usage for %s: today=%s kWh, 7 days=%s kWh, 30 days=%s kWh",
                thermostats[thermostat_id].name,
                totals.today if totals else None,
                totals.last_7_days if totals else None,
                totals.last_30_days if totals else None,
            )
        return usage

    @staticmethod
    def _totals(records: list[dict[str, Any]]) -> SchluterEnergyTotals | None:
        """Sum the hourly values; records are newest day first."""
        if not records:
            return None
        daily = [SchluterEnergyUsageCoordinator._day_total(r) for r in records[:30]]
        return SchluterEnergyTotals(
            today=daily[0],
            last_7_days=math.fsum(daily[:7]),
            last_30_days=math.fsum(daily),
        )

    @staticmethod
    def _day_total(record: dict[str, Any]) -> float:
        hours = record.get("Usage")
        if not isinstance(hours, list):
            raise UpdateFailed("Energy usage response has no hourly usage list")
        values: list[float] = []
        for hour in hours:
            if not isinstance(hour, dict) or "EnergyKWattHour" not in hour:
                raise UpdateFailed("Energy usage response has an invalid hourly record")
            value = hour["EnergyKWattHour"]
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
            ):
                raise UpdateFailed("Energy usage response has an invalid energy value")
            values.append(float(value))
        return math.fsum(values)


@dataclass
class SchluterData:
    api: SchluterApi
    coordinator: SchluterDataUpdateCoordinator
    energy_coordinator: SchluterEnergyUsageCoordinator | None = None
