"""Spotřeba v dlouhodobých statistikách (zdroj pro Energy dashboard).

Portál zveřejňuje spotřebu se zpožděním, běžný senzor by ji proto připsal špatnému
času. Externí statistika má u každé hodnoty skutečný začátek měřeného úseku.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from .const import DOMAIN, HISTORY_MONTHS


def statistic_id(meter_id: str) -> str:
    return f"{DOMAIN}:spotreba_{meter_id}"


def cost_statistic_id(meter_id: str) -> str:
    return f"{DOMAIN}:naklady_{meter_id}"


def price_on(prices: dict[str, float], day: date) -> float:
    """Cena platná v daný den; pro dny před první cenou platí ta první."""
    valid = [start for start in prices if start <= day.isoformat()]
    return prices[max(valid) if valid else min(prices)]


def months_to_fetch(today: date, stored: Iterable[datetime]) -> list[tuple[int, int]]:
    """Vždy minulý a tento měsíc (portál hodnoty doplňuje zpětně), po výpadku i starší."""
    current = today.year * 12 + today.month - 1
    first = current - HISTORY_MONTHS + 1
    starts = [dt_util.as_local(start) for start in stored]
    # Verze do 0.3 ukládaly celý den na půlnoc; taková historie se stáhne znovu po úsecích.
    if any(start.hour for start in starts):
        last = max(starts)
        first = max(first, min(current - 1, last.year * 12 + last.month - 1))
    return [(i // 12, i % 12 + 1) for i in range(first, current + 1)]


async def async_stored(hass: HomeAssistant, stat_id: str) -> dict[datetime, float]:
    """Už uložené hodnoty statistiky (spotřeba v m³ nebo náklady)."""
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        dt_util.utc_from_timestamp(0),
        None,
        {stat_id},
        "hour",
        {"volume": UnitOfVolume.CUBIC_METERS},
        {"state"},
    )
    return {
        dt_util.utc_from_timestamp(row["start"]): row["state"] or 0.0
        for row in rows.get(stat_id, [])
    }


def async_store_consumption(
    hass: HomeAssistant, meter_id: str, stored: dict[datetime, float], fetched: dict[datetime, int]
) -> dict[datetime, float]:
    """Uloží stažené úseky a přepočítá součty od prvního z nich dál. Vrátí všechny v m³."""
    if not fetched:
        return stored
    first = min(fetched)
    merged = {**stored, **{start: liters / 1000 for start, liters in fetched.items()}}
    total = 0.0
    data: list[StatisticData] = []
    for start in sorted(merged):
        total += merged[start]
        if start >= first:
            data.append(StatisticData(start=start, state=merged[start], sum=round(total, 3)))
    async_add_external_statistics(
        hass,
        StatisticMetaData(
            source=DOMAIN,
            statistic_id=statistic_id(meter_id),
            name=f"BVK vodoměr {meter_id} spotřeba",
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            unit_class=VolumeConverter.UNIT_CLASS,
            unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        ),
        data,
    )
    return merged


def async_store_costs(
    hass: HomeAssistant,
    meter_id: str,
    stored: dict[datetime, float],
    consumption: dict[datetime, float],
    prices: dict[str, float],
) -> None:
    """Dopočítá náklady ze spotřeby; zapisuje až od prvního úseku, který se změnil."""
    total = 0.0
    changed = False
    data: list[StatisticData] = []
    for start in sorted(consumption):
        cost = consumption[start] * price_on(prices, dt_util.as_local(start).date())
        total += cost
        changed = changed or start not in stored or abs(stored[start] - cost) > 0.001
        if changed:
            data.append(StatisticData(start=start, state=round(cost, 4), sum=round(total, 4)))
    if not data:
        return
    async_add_external_statistics(
        hass,
        StatisticMetaData(
            source=DOMAIN,
            statistic_id=cost_statistic_id(meter_id),
            name=f"BVK vodoměr {meter_id} náklady",
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            unit_class=None,
            unit_of_measurement=hass.config.currency,
        ),
        data,
    )
