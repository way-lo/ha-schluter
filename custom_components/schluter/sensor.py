"""Break out the temperature of the thermostat into a separate sensor entity."""
from datetime import datetime, timezone

from aioschluter import Thermostat

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature, UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import SchluterData
from .const import DOMAIN, MODE_TEMPORARY_HOLD, ZERO_WATTS
from .entity import SchluterEntity
from .helpers import accumulate_energy, parse_comfort_end


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Add sensors for passed config_entry in HA."""
    data: SchluterData = hass.data[DOMAIN][config_entry.entry_id]

    # Add the Temperature Sensor
    async_add_entities(
        SchluterTemperatureSensor(data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )

    # Add the Target Temperature Sensor
    async_add_entities(
        SchluterTargetTemperatureSensor(data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )

    # Add the Power Sensor
    async_add_entities(
        SchluterPowerSensor(data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )

    # Add the price per kwh Sensor
    async_add_entities(
        SchluterEnergyPriceSensor(data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )

    # Add the temporary hold end time Sensor
    async_add_entities(
        SchluterComfortEndSensor(data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )

    # Add the virtual/calculated KwH Sensor
    async_add_entities(
        SchluterEnergySensor(data.coordinator, thermostat_id)
        for thermostat_id in data.coordinator.data
    )


class SchluterTargetTemperatureSensor(
    SchluterEntity, SensorEntity
):
    """Representation of a Sensor."""

    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[str, dict[str, Thermostat]]],
        thermostat_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, thermostat_id)
        self._attr_name = coordinator.data[thermostat_id].name + " Target Temperature"
        self._thermostat_id = thermostat_id
        self._attr_unique_id = (
            f"{coordinator.data[thermostat_id].name}-target-{self._attr_device_class}"
        )

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def native_value(self) -> float:
        """Return the state of the sensor."""
        return self.coordinator.data[self._thermostat_id].set_point_temp


class SchluterTemperatureSensor(SchluterEntity, SensorEntity):
    """Representation of a Sensor."""

    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[str, dict[str, Thermostat]]],
        thermostat_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, thermostat_id)
        self._attr_name = coordinator.data[thermostat_id].name + " Current Temperature"
        self._thermostat_id = thermostat_id
        self._attr_unique_id = (
            f"{coordinator.data[thermostat_id].name}-{self._attr_device_class}"
        )

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def native_value(self) -> float:
        """Return the state of the sensor."""
        return self.coordinator.data[self._thermostat_id].temperature


class SchluterPowerSensor(SchluterEntity, SensorEntity):
    """Representation of a Sensor."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[str, dict[str, Thermostat]]],
        thermostat_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, thermostat_id)
        self._attr_name = coordinator.data[thermostat_id].name + " Power"
        self._thermostat_id = thermostat_id
        self._attr_unique_id = (
            f"{coordinator.data[thermostat_id].name}-{self._attr_device_class}"
        )

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def native_value(self) -> int:
        """Return the state of the sensor."""
        if self.coordinator.data[self._thermostat_id].is_heating:
            return self.coordinator.data[self._thermostat_id].load_measured_watt
        return ZERO_WATTS


class SchluterEnergySensor(SchluterEntity, RestoreEntity, SensorEntity):
    """Energy used by the thermostat, in kWh, counted up from measured power.

    The total is kept across restarts. Time while Home Assistant or the cloud
    connection is down is not counted.
    """

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[str, dict[str, Thermostat]]],
        thermostat_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, thermostat_id)
        self._attr_name = coordinator.data[thermostat_id].name + " Energy"
        self._thermostat_id = thermostat_id
        # Same ID as before, so existing installs keep the entity.
        self._attr_unique_id = (
            f"{coordinator.data[thermostat_id].name}-{self._attr_device_class}"
        )
        self._total_kwh = 0.0
        self._last_time: datetime | None = None
        self._last_watts = 0.0

    async def async_added_to_hass(self) -> None:
        """Restore the running total."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            try:
                self._total_kwh = float(last_state.state)
            except ValueError:
                self._total_kwh = 0.0
        self._remember_reading()

    def _watts_now(self) -> float:
        thermostat = self.coordinator.data[self._thermostat_id]
        return thermostat.load_measured_watt if thermostat.is_heating else ZERO_WATTS

    def _remember_reading(self) -> None:
        self._last_time = datetime.now(timezone.utc)
        self._last_watts = self._watts_now()

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def native_value(self) -> float:
        """Return the total energy used, in kWh."""
        return round(self._total_kwh, 3)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Add the energy used since the last reading."""
        now = datetime.now(timezone.utc)
        self._total_kwh = accumulate_energy(
            self._total_kwh, self._last_time, self._last_watts, now
        )
        self._last_time = now
        self._last_watts = self._watts_now()
        self.async_write_ha_state()


class SchluterEnergyPriceSensor(SchluterEntity, SensorEntity):
    """Representation of a Sensor."""

    # A rate in $/kWh is not a monetary total, so it has no device or state
    # class (HA rejects "monetary" with "total_increasing").
    _attr_native_unit_of_measurement = "$/kWh"
    _attr_icon = "mdi:currency-usd"

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[str, dict[str, Thermostat]]],
        thermostat_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, thermostat_id)
        self._attr_name = coordinator.data[thermostat_id].name + " Price"
        self._thermostat_id = thermostat_id
        # Keep the original ID ("-monetary" came from the old device class) so
        # existing installs keep the same entity.
        self._attr_unique_id = f"{coordinator.data[thermostat_id].name}-monetary"

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def native_value(self) -> float:
        """Return the state of the sensor."""
        return self.coordinator.data[self._thermostat_id].kwh_charge


class SchluterComfortEndSensor(SchluterEntity, SensorEntity):
    """When the current temporary hold ends (unknown if there is none)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:timer-outline"

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[dict[str, dict[str, Thermostat]]],
        thermostat_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, thermostat_id)
        thermostat = coordinator.data[thermostat_id]
        self._thermostat_id = thermostat_id
        self._attr_name = thermostat.name + " Comfort end time"
        self._attr_unique_id = f"{thermostat.serial_number}_comfort_end_time"

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def native_value(self) -> datetime | None:
        """Return the end of the temporary hold, only while one is active."""
        thermostat = self.coordinator.data[self._thermostat_id]
        if thermostat.regulation_mode != MODE_TEMPORARY_HOLD:
            return None
        end = parse_comfort_end(getattr(thermostat, "_comfort_end_time", None))
        if end is None or end <= datetime.now(timezone.utc):
            return None
        return end
