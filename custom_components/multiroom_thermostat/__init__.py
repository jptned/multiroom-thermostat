"""Multiroom Thermostat: let a base thermostat run until every room is warm."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .controller import MultiroomController

PLATFORMS: list[Platform] = [Platform.CLIMATE]

type MultiroomConfigEntry = ConfigEntry[MultiroomController]


async def async_setup_entry(hass: HomeAssistant, entry: MultiroomConfigEntry) -> bool:
    """Set up Multiroom Thermostat from a config entry."""
    controller = MultiroomController(hass, entry)
    entry.runtime_data = controller

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    controller.async_start()
    entry.async_on_unload(controller.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MultiroomConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(hass: HomeAssistant, entry: MultiroomConfigEntry) -> None:
    """Reload when the base entity or the set of rooms changes."""
    await hass.config_entries.async_reload(entry.entry_id)
