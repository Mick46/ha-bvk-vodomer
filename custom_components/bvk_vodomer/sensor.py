"""Senzory vodoměru.

Spotřeby za den a měsíc schválně nemají state_class: do Energy dashboardu patří
externí statistika ze stats.py, která má správná data.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import BvkConfigEntry, BvkCoordinator, MeterData


@dataclass(frozen=True, kw_only=True)
class BvkSensorDescription(SensorEntityDescription):
    value: Callable[[MeterData], float | datetime | None]
    attributes: Callable[[MeterData], dict[str, Any]] | None = None


def _last_reading(data: MeterData) -> datetime | None:
    when = data.reading.last_reading
    return when.replace(tzinfo=dt_util.get_default_time_zone()) if when else None


def _previous_month(data: MeterData) -> float | None:
    days = data.month(previous=True)
    return sum(days.values()) / 1000 if days else None


SENSORS = (
    BvkSensorDescription(
        key="total",
        translation_key="total",
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
        value=lambda data: data.reading.total_m3,
    ),
    BvkSensorDescription(
        key="last_reading",
        translation_key="last_reading",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=_last_reading,
    ),
    BvkSensorDescription(
        key="last_day",
        translation_key="last_day",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        suggested_display_precision=0,
        value=lambda data: data.daily[data.last_day] if data.last_day else None,
        attributes=lambda data: {"date": data.last_day.isoformat() if data.last_day else None},
    ),
    BvkSensorDescription(
        key="this_month",
        translation_key="this_month",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
        value=lambda data: sum(data.month().values()) / 1000,
        attributes=lambda data: {"days_with_data": len(data.month())},
    ),
    BvkSensorDescription(
        key="previous_month",
        translation_key="previous_month",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=3,
        value=_previous_month,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BvkConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        BvkSensor(coordinator, meter_id, description)
        for meter_id in coordinator.data
        for description in SENSORS
    )


class BvkSensor(CoordinatorEntity[BvkCoordinator], SensorEntity):
    """Jedna hodnota jednoho vodoměru."""

    _attr_has_entity_name = True
    entity_description: BvkSensorDescription

    def __init__(
        self, coordinator: BvkCoordinator, meter_id: str, description: BvkSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._meter_id = meter_id
        self._attr_unique_id = f"{meter_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, meter_id)},
            name=f"Vodoměr {meter_id}",
            manufacturer="Brněnské vodárny a kanalizace",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://zis.bvk.cz/",
        )

    @property
    def available(self) -> bool:
        return super().available and self._meter_id in self.coordinator.data

    @property
    def native_value(self) -> float | datetime | None:
        return self.entity_description.value(self.coordinator.data[self._meter_id])

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes is None:
            return None
        return self.entity_description.attributes(self.coordinator.data[self._meter_id])
