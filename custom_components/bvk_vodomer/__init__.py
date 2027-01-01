"""Integrace BVK Vodoměr pro Home Assistant.

Čte stav chytrého vodoměru Brněnských vodáren a kanalizací ze zákaznického portálu
a denní spotřebu ukládá do statistik pro Energy dashboard.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from .const import PLATFORMS
from .coordinator import BvkConfigEntry, BvkCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: BvkConfigEntry) -> bool:
    coordinator = BvkCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BvkConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
