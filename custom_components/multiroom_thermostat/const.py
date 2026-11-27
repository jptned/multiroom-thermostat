"""Constants for the Multiroom Thermostat integration."""

from __future__ import annotations

DOMAIN = "multiroom_thermostat"

CONF_BASE_ENTITY = "base_entity"
CONF_SENSOR = "sensor"

# Default for the main thermostat's high ("cool") setpoint: the base
# thermostat is never set higher than this, however cold a room is.
DEFAULT_MAX_SETPOINT = 24.0

SUBENTRY_TYPE_ROOM = "room"

MAIN_ZONE_ID = "main"

DEFAULT_TARGET_TEMP = 20.0
DEFAULT_MIN_TEMP = 5.0
DEFAULT_MAX_TEMP = 30.0
DEFAULT_STEP = 0.5

# Wait this long after a change before (re)computing and pushing a new
# setpoint to the base thermostat. Keeps cloud thermostats from being
# flooded when several sensors update at once.
UPDATE_COOLDOWN_SECONDS = 10
