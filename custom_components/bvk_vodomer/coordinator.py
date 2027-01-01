"""Koordinátor: pravidelné stažení dat z portálu a zápis do statistik."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import BvkAuthError, BvkClient, BvkError, Place, Reading
from .const import CONF_PRICES, DOMAIN, MAX_LOGIN_FAILURES, SCAN_INTERVAL
from .stats import (
    async_store_consumption,
    async_store_costs,
    async_stored,
    cost_statistic_id,
    months_to_fetch,
    statistic_id,
)

_LOGGER = logging.getLogger(__name__)

type BvkConfigEntry = ConfigEntry[BvkCoordinator]


@dataclass(frozen=True)
class MeterData:
    """Data jednoho vodoměru. daily jsou litry aspoň za minulý a tento měsíc."""

    reading: Reading
    daily: dict[date, int]
    today: date

    @property
    def last_day(self) -> date | None:
        return max(self.daily, default=None)

    def month(self, previous: bool = False) -> dict[date, int]:
        day = self.today.replace(day=1)
        if previous:
            day -= timedelta(days=1)
        return {
            d: liters
            for d, liters in self.daily.items()
            if (d.year, d.month) == (day.year, day.month)
        }


class BvkCoordinator(DataUpdateCoordinator[dict[str, MeterData]]):
    """Data všech chytrých vodoměrů účtu, klíčem je číslo odběrného místa."""

    config_entry: BvkConfigEntry

    def __init__(self, hass: HomeAssistant, entry: BvkConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL
        )
        self._login_failures = 0

    async def _async_update_data(self) -> dict[str, MeterData]:
        run = self.hass.async_add_executor_job
        client = BvkClient(self.config_entry.data[CONF_USERNAME], self.config_entry.data[CONF_PASSWORD])
        try:
            await run(client.login)
            self._login_failures = 0
            places = await run(client.smart_places)
        except BvkAuthError as err:
            self._login_failures += 1
            # Při startu hned: jinak by HA heslo zkoušelo dokola a účet by se mohl zablokovat.
            if self.data is None or self._login_failures >= MAX_LOGIN_FAILURES:
                raise ConfigEntryAuthFailed(str(err)) from err
            raise UpdateFailed(str(err)) from err
        except BvkError as err:
            raise UpdateFailed(str(err)) from err
        if not places:
            raise UpdateFailed("Na účtu BVK není žádné odběrné místo s chytrým vodoměrem")

        result: dict[str, MeterData] = {}
        error: BvkError | None = None
        for place in places:
            try:
                meter = await self._async_update_meter(client, place)
            except BvkError as err:
                # jedno nefunkční místo nesmí shodit ostatní
                _LOGGER.warning("Vodoměr se nepodařilo načíst: %s", err)
                error = err
            else:
                result[meter.reading.meter_id] = meter
        if not result:
            raise UpdateFailed(str(error))
        return result

    async def _async_update_meter(self, client: BvkClient, place: Place) -> MeterData:
        run = self.hass.async_add_executor_job
        reading = await run(client.open_meter, place)
        today = dt_util.now().date()
        stored = await async_stored(self.hass, statistic_id(reading.meter_id))
        months = months_to_fetch(today, stored)
        curve = await run(client.consumption, months)
        zone = dt_util.get_default_time_zone()
        consumption = async_store_consumption(
            self.hass,
            reading.meter_id,
            stored,
            {dt_util.as_utc(start.replace(tzinfo=zone)): liters for start, liters in curve.items()},
        )
        if prices := self.config_entry.options.get(CONF_PRICES):
            costs = await async_stored(self.hass, cost_statistic_id(reading.meter_id))
            async_store_costs(self.hass, reading.meter_id, costs, consumption, prices)
        daily: defaultdict[date, int] = defaultdict(int)
        for start, liters in curve.items():
            daily[start.date()] += liters
        _LOGGER.debug("Načteno %d úseků za %d měsíců", len(curve), len(months))
        return MeterData(reading, dict(daily), today)
