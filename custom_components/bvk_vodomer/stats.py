"""Denní spotřeba v dlouhodobých statistikách (zdroj pro Energy dashboard).

Portál zveřejňuje spotřebu se zpožděním, běžný senzor by ji proto připsal špatnému
dni. Externí statistika má u každé hodnoty skutečné datum.
"""

from __future__ import annotations

from datetime import date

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


def months_to_fetch(today: date, last: date | None) -> list[tuple[int, int]]:
    """Vždy minulý a tento měsíc (portál hodnoty doplňuje zpětně), po výpadku i starší."""
    current = today.year * 12 + today.month - 1
    first = current - HISTORY_MONTHS + 1
    if last is not None:
        first = max(first, min(current - 1, last.year * 12 + last.month - 1))
    return [(i // 12, i % 12 + 1) for i in range(first, current + 1)]


async def async_stored_days(hass: HomeAssistant, meter_id: str) -> dict[date, float]:
    """Už uložená denní spotřeba v m³."""
    stat_id = statistic_id(meter_id)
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
        dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).date(): row["state"] or 0.0
        for row in rows.get(stat_id, [])
    }


def async_store_days(
    hass: HomeAssistant, meter_id: str, stored: dict[date, float], fetched: dict[date, int]
) -> None:
    """Uloží stažené dny a přepočítá součty od prvního z nich dál."""
    if not fetched:
        return
    first = min(fetched)
    merged = {**stored, **{day: liters / 1000 for day, liters in fetched.items()}}
    total = 0.0
    data: list[StatisticData] = []
    for day in sorted(merged):
        total += merged[day]
        if day >= first:
            data.append(
                StatisticData(
                    start=dt_util.start_of_local_day(day),
                    state=merged[day],
                    sum=round(total, 3),
                )
            )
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
