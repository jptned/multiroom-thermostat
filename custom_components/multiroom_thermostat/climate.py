"""Virtual climate entities: one for the main room and one per extra room.

The main room's thermostat has a setpoint range (heat_cool):
  * low  (heat) setpoint = the main room's own target temperature
  * high (cool) setpoint = the cap: the base thermostat is never set above it
Extra rooms have a single heat setpoint.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import MultiroomConfigEntry
from .const import (
    DEFAULT_MAX_SETPOINT,
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    DEFAULT_STEP,
    DEFAULT_TARGET_TEMP,
    DOMAIN,
    MAIN_ZONE_ID,
)
from .controller import MultiroomController, Zone

ROOM_FEATURES = (
    ClimateEntityFeature.TARGET_TEMPERATURE
    | ClimateEntityFeature.TURN_ON
    | ClimateEntityFeature.TURN_OFF
)
MAIN_FEATURES = (
    ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
    | ClimateEntityFeature.TURN_ON
    | ClimateEntityFeature.TURN_OFF
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MultiroomConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the climate entities."""
    controller = entry.runtime_data
    async_add_entities([ZoneClimate(controller, controller.zones[MAIN_ZONE_ID])])
    for zone_id, zone in controller.zones.items():
        if zone_id == MAIN_ZONE_ID:
            continue
        async_add_entities(
            [ZoneClimate(controller, zone)], config_subentry_id=zone_id
        )


class ZoneClimate(ClimateEntity, RestoreEntity):
    """A virtual thermostat for one room."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_min_temp = DEFAULT_MIN_TEMP
    _attr_max_temp = DEFAULT_MAX_TEMP
    _attr_target_temperature_step = DEFAULT_STEP

    def __init__(self, controller: MultiroomController, zone: Zone) -> None:
        self._controller = controller
        self._zone = zone
        self._is_main = zone.zone_id == MAIN_ZONE_ID
        self._on_mode = HVACMode.HEAT_COOL if self._is_main else HVACMode.HEAT
        self._attr_hvac_modes = [self._on_mode, HVACMode.OFF]
        self._attr_supported_features = MAIN_FEATURES if self._is_main else ROOM_FEATURES
        self._attr_translation_key = "main" if self._is_main else "room"
        entry_id = controller.entry.entry_id
        self._attr_unique_id = f"{entry_id}_{zone.zone_id}"
        self._attr_native_temperature_unit = controller.hass.config.units.temperature_unit
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=zone.name,
            manufacturer="Multiroom Thermostat",
            model="Main room" if self._is_main else "Room",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            if last.state in (HVACMode.HEAT, HVACMode.HEAT_COOL, HVACMode.OFF):
                self._zone.enabled = last.state != HVACMode.OFF
            attrs = last.attributes
            # Main room stores its target as target_temp_low; older versions
            # (and rooms) used a single "temperature".
            target = attrs.get(ATTR_TARGET_TEMP_LOW) if self._is_main else None
            if target is None:
                target = attrs.get(ATTR_TEMPERATURE)
            if target is not None:
                self._zone.target = float(target)
            if self._is_main and (cap := attrs.get(ATTR_TARGET_TEMP_HIGH)) is not None:
                self._zone.cap = float(cap)
        if self._zone.target is None:
            self._zone.target = DEFAULT_TARGET_TEMP
        if self._is_main and self._zone.cap < self._zone.target:
            self._zone.cap = max(DEFAULT_MAX_SETPOINT, self._zone.target)
        self.async_on_remove(self._controller.async_add_listener(self._handle_update))
        self._controller.async_request_control()

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    # ----- state -----------------------------------------------------------

    @property
    def native_current_temperature(self) -> float | None:
        return self._controller.zone_current_temperature(self._zone)

    @property
    def native_target_temperature(self) -> float | None:
        return None if self._is_main else self._zone.target

    @property
    def native_target_temperature_low(self) -> float | None:
        return self._zone.target if self._is_main else None

    @property
    def native_target_temperature_high(self) -> float | None:
        return self._zone.cap if self._is_main else None

    @property
    def hvac_mode(self) -> HVACMode:
        return self._on_mode if self._zone.enabled else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        if not self._zone.enabled:
            return HVACAction.OFF
        diff = self._controller.zone_difference(self._zone)
        if diff is not None and diff > 0 and self._controller.base_is_heating:
            return HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def available(self) -> bool:
        return self.native_current_temperature is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {
            "temperature_difference": self._controller.zone_difference(self._zone),
        }
        if self._is_main:
            result = self._controller.last_result
            attrs.update(
                {
                    "base_entity": self._controller.base_entity_id,
                    "control_status": result.status,
                    "computed_base_setpoint": result.setpoint,
                    "max_temperature_difference": result.max_difference,
                    "leading_room": result.leading_zone,
                    "capped": result.capped,
                }
            )
        else:
            attrs["sensor_entity"] = self._zone.sensor_entity_id
        return attrs

    # ----- commands --------------------------------------------------------

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if self._is_main:
            low = kwargs.get(ATTR_TARGET_TEMP_LOW, self._zone.target)
            high = kwargs.get(ATTR_TARGET_TEMP_HIGH, self._zone.cap)
            if low is not None and high is not None and float(low) > float(high):
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="low_above_high",
                    translation_placeholders={"low": str(low), "high": str(high)},
                )
            self._zone.target = float(low)
            self._zone.cap = float(high)
        elif (temp := kwargs.get(ATTR_TEMPERATURE)) is not None:
            self._zone.target = float(temp)
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            self._zone.enabled = mode != HVACMode.OFF
        self.async_write_ha_state()
        self._controller.async_request_control()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        self._zone.enabled = hvac_mode != HVACMode.OFF
        self.async_write_ha_state()
        self._controller.async_request_control()
