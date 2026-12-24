"""Break out the temperature of the thermostat into a separate sensor entity."""
from datetime import datetime, timezone

from aioschluter import Thermostat

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature, UnitOfEnergy, UnitOfPower
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from . import SchluterData
from .const import DOMAIN, MODE_TEMPORARY_HOLD, ZERO_WATTS
from .entity import SchluterEntity
from .helpers import parse_comfort_end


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

    # Add the energy sensors (kWh recorded by the Schluter cloud)
    if data.energy_coordinator is not None:
        async_add_entities(
            SchluterEnergyUsedSensor(
                data.coordinator, data.energy_coordinator, thermostat_id, period
            )
            for thermostat_id in data.coordinator.data
            for period in ENERGY_PERIODS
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


# (period, name suffix, unique-id suffix, state class)
# "Today" starts again every day, which Home Assistant statistics treat as a
# normal reset. The 7 and 30 day figures are rolling windows that can go down,
# so they get no state class and stay out of long-term statistics.
ENERGY_PERIODS = {
    "today": ("Energy Used Today", "energy", SensorStateClass.TOTAL_INCREASING),
    "last_7_days": ("Energy Used Last 7 Days", "energy-last-7-days", None),
    "last_30_days": ("Energy Used Last 30 Days", "energy-last-30-days", None),
}


class SchluterEnergyUsedSensor(CoordinatorEntity, SensorEntity):
    """kWh used over a period, as recorded by the Schluter cloud."""

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        thermostat_coordinator: DataUpdateCoordinator,
        energy_coordinator: DataUpdateCoordinator,
        thermostat_id: str,
        period: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(energy_coordinator)
        self._thermostat_coordinator = thermostat_coordinator
        self._thermostat_id = thermostat_id
        self._period = period
        suffix, unique_suffix, state_class = ENERGY_PERIODS[period]
        name = thermostat_coordinator.data[thermostat_id].name
        self._attr_name = f"{name} {suffix}"
        # "today" keeps the ID of the old Energy sensor, so it stays the same
        # entity (and the Energy dashboard keeps its history).
        self._attr_unique_id = f"{name}-{unique_suffix}"
        self._attr_state_class = state_class

    @property
    def device_info(self):
        """Return information to link this entity."""
        return {
            "identifiers": {(DOMAIN, self._thermostat_id)},
        }

    @property
    def _totals(self):
        return (self.coordinator.data or {}).get(self._thermostat_id)

    @property
    def available(self) -> bool:
        """Available when the cloud returned usage and the device is online."""
        thermostat = (self._thermostat_coordinator.data or {}).get(self._thermostat_id)
        return (
            self.coordinator.last_update_success
            and self._totals is not None
            and thermostat is not None
            and getattr(thermostat, "is_online", True)
        )

    @property
    def native_value(self) -> float | None:
        """Return kWh for this period."""
        totals = self._totals
        return None if totals is None else getattr(totals, self._period)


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
