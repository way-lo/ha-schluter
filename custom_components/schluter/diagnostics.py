"""Diagnostics support for the Schluter integration."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN

TO_REDACT = {
    "username",
    "password",
    "sessionid",
    "session_id",
    "token",
    "title",
    "unique_id",
    "serial_number",
    "name",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = hass.data[DOMAIN][entry.entry_id]
    thermostats = {
        "thermostat_%d" % index: vars(thermostat)
        for index, thermostat in enumerate(data.coordinator.data.values(), start=1)
    }
    return async_redact_data(
        {"entry": entry.as_dict(), "thermostats": thermostats}, TO_REDACT
    )
