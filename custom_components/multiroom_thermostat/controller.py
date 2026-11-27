"""Control logic: drive the base thermostat from per-room virtual setpoints."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
import math
from typing import TYPE_CHECKING

from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_TARGET_TEMP_STEP,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    CONF_BASE_ENTITY,
    CONF_SENSOR,
    DEFAULT_MAX_SETPOINT,
    DEFAULT_STEP,
    MAIN_ZONE_ID,
    SUBENTRY_TYPE_ROOM,
    UPDATE_COOLDOWN_SECONDS,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)


@dataclass
class Zone:
    """One room (or the main room) with a virtual setpoint."""

    zone_id: str
    name: str
    sensor_entity_id: str | None  # None = main zone, reads the base thermostat
    target: float | None = None
    enabled: bool = True
    # Main zone only: its high ("cool") setpoint, the cap on the base setpoint.
    cap: float = DEFAULT_MAX_SETPOINT


@dataclass
class ControlResult:
    """Outcome of the last control cycle, shown as attributes on the main entity."""

    status: str
    setpoint: float | None = None
    max_difference: float | None = None
    leading_zone: str | None = None
    capped: bool = False


def _ceil_to_step(value: float, step: float) -> float:
    return round(math.ceil(round(value / step, 6)) * step, 2)


def _floor_to_step(value: float, step: float) -> float:
    return round(math.floor(round(value / step, 6)) * step, 2)


def compute_base_setpoint(
    base_current: float,
    differences: dict[str, float],
    step: float = DEFAULT_STEP,
    min_temp: float | None = None,
    max_temp: float | None = None,
) -> tuple[float, float, str]:
    """Return (setpoint, max_difference, leading_zone_name).

    setpoint = base current temperature + max(setpoint - current) over all zones.

    The result is snapped to the thermostat's step so it keeps its meaning:
    when any room still needs heat it is rounded *up* (so it stays above the
    base's current temperature and the boiler keeps running); when every room
    is satisfied it is rounded *down* (so the base doesn't heat).
    """
    leading_zone, max_difference = max(differences.items(), key=lambda kv: kv[1])
    raw = base_current + max_difference
    if max_difference > 0:
        setpoint = _ceil_to_step(raw, step)
    else:
        setpoint = _floor_to_step(raw, step)
    if min_temp is not None:
        setpoint = max(setpoint, min_temp)
    if max_temp is not None:
        setpoint = min(setpoint, max_temp)
    return setpoint, max_difference, leading_zone


def _float_or_none(value) -> float | None:
    if value in (None, STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class MultiroomController:
    """Owns the zones and pushes the computed setpoint to the base thermostat."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.base_entity_id: str = entry.data[CONF_BASE_ENTITY]
        self.zones: dict[str, Zone] = {
            MAIN_ZONE_ID: Zone(MAIN_ZONE_ID, entry.title, None),
        }
        for subentry in entry.subentries.values():
            if subentry.subentry_type != SUBENTRY_TYPE_ROOM:
                continue
            self.zones[subentry.subentry_id] = Zone(
                subentry.subentry_id, subentry.title, subentry.data[CONF_SENSOR]
            )
        self.last_result = ControlResult(status="starting")
        self._listeners: list[Callable[[], None]] = []
        self._unsub: CALLBACK_TYPE | None = None
        self._debouncer = Debouncer(
            hass,
            _LOGGER,
            cooldown=UPDATE_COOLDOWN_SECONDS,
            immediate=False,
            function=self._async_control,
        )

    # ----- lifecycle -------------------------------------------------------

    @callback
    def async_start(self) -> None:
        """Start listening to the base thermostat and room sensors."""
        entity_ids = [self.base_entity_id] + [
            z.sensor_entity_id for z in self.zones.values() if z.sensor_entity_id
        ]
        self._unsub = async_track_state_change_event(
            self.hass, entity_ids, self._async_source_changed
        )
        self.async_request_control()

    @callback
    def async_stop(self) -> None:
        """Stop listening."""
        if self._unsub:
            self._unsub()
            self._unsub = None
        self._debouncer.async_shutdown()

    # ----- listeners (entities) --------------------------------------------

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Register an entity to be refreshed when anything changes."""
        self._listeners.append(update)

        @callback
        def _remove() -> None:
            self._listeners.remove(update)

        return _remove

    @callback
    def _async_notify(self) -> None:
        for update in list(self._listeners):
            update()

    @callback
    def _async_source_changed(self, event: Event) -> None:
        self._async_notify()
        self.async_request_control()

    @callback
    def async_request_control(self) -> None:
        """Schedule a control cycle (debounced)."""
        self.hass.async_create_task(self._debouncer.async_call())

    # ----- reading state ---------------------------------------------------

    @property
    def base_state(self):
        return self.hass.states.get(self.base_entity_id)

    def zone_current_temperature(self, zone: Zone) -> float | None:
        """Current temperature of a zone (main zone = base thermostat)."""
        if zone.sensor_entity_id is None:
            base = self.base_state
            if base is None:
                return None
            return _float_or_none(base.attributes.get(ATTR_CURRENT_TEMPERATURE))
        state = self.hass.states.get(zone.sensor_entity_id)
        return _float_or_none(state.state if state else None)

    def zone_difference(self, zone: Zone) -> float | None:
        """Setpoint minus current temperature, or None if not participating."""
        if not zone.enabled or zone.target is None:
            return None
        current = self.zone_current_temperature(zone)
        if current is None:
            return None
        return round(zone.target - current, 2)

    @property
    def base_is_heating(self) -> bool:
        base = self.base_state
        return bool(base and base.attributes.get("hvac_action") == "heating")

    # ----- control ---------------------------------------------------------

    async def _async_control(self) -> None:
        result = await self._async_compute_and_apply()
        if result.status != self.last_result.status or result != self.last_result:
            _LOGGER.debug("Control result: %s", result)
        self.last_result = result
        self._async_notify()

    async def _async_compute_and_apply(self) -> ControlResult:
        main = self.zones[MAIN_ZONE_ID]
        if not main.enabled:
            return ControlResult(status="off")

        base = self.base_state
        if base is None or base.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return ControlResult(status="base_unavailable")
        if base.state != HVACMode.HEAT:
            return ControlResult(status=f"base_not_heating_mode ({base.state})")

        base_current = _float_or_none(base.attributes.get(ATTR_CURRENT_TEMPERATURE))
        if base_current is None:
            return ControlResult(status="base_temperature_unknown")

        differences = {
            zone.name: diff
            for zone in self.zones.values()
            if (diff := self.zone_difference(zone)) is not None
        }
        if not differences:
            return ControlResult(status="no_active_rooms")

        step = _float_or_none(base.attributes.get(ATTR_TARGET_TEMP_STEP)) or DEFAULT_STEP
        base_max = _float_or_none(base.attributes.get(ATTR_MAX_TEMP))
        max_temp = main.cap if base_max is None else min(base_max, main.cap)
        setpoint, max_diff, leading = compute_base_setpoint(
            base_current,
            differences,
            step,
            _float_or_none(base.attributes.get(ATTR_MIN_TEMP)),
            max_temp,
        )
        uncapped, _, _ = compute_base_setpoint(base_current, differences, step)
        result = ControlResult(
            "ok", setpoint, max_diff, leading, capped=uncapped > setpoint
        )

        current_target = _float_or_none(base.attributes.get(ATTR_TEMPERATURE))
        if current_target is not None and abs(current_target - setpoint) < 0.01:
            return result

        _LOGGER.debug(
            "Setting %s to %.1f (base %.1f + %.2f from %s)",
            self.base_entity_id, setpoint, base_current, max_diff, leading,
        )
        try:
            await self.hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_TEMPERATURE,
                {ATTR_ENTITY_ID: self.base_entity_id, ATTR_TEMPERATURE: setpoint},
                blocking=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Could not set %s: %s", self.base_entity_id, err)
            return ControlResult("error", setpoint, max_diff, leading)
        return result
