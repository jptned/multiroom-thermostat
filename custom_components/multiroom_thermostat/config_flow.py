"""Config flow: pick the base thermostat, then add rooms as subentries."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import CONF_BASE_ENTITY, CONF_SENSOR, DOMAIN, SUBENTRY_TYPE_ROOM

BASE_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=CLIMATE_DOMAIN)
)
SENSOR_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(
        domain=SENSOR_DOMAIN, device_class=SensorDeviceClass.TEMPERATURE
    )
)


class MultiroomThermostatConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a multiroom thermostat around one base thermostat."""

    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_TYPE_ROOM: RoomSubentryFlow}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            await self.async_set_unique_id(user_input[CONF_BASE_ENTITY])
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={CONF_BASE_ENTITY: user_input[CONF_BASE_ENTITY]},
            )
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default="Main room"): str,
                    vol.Required(CONF_BASE_ENTITY): BASE_SELECTOR,
                }
            ),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            return self.async_update_reload_and_abort(
                entry,
                unique_id=user_input[CONF_BASE_ENTITY],
                data_updates={CONF_BASE_ENTITY: user_input[CONF_BASE_ENTITY]},
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_BASE_ENTITY): BASE_SELECTOR}),
                entry.data,
            ),
        )


class RoomSubentryFlow(ConfigSubentryFlow):
    """Add or edit a room."""

    @staticmethod
    def _schema() -> vol.Schema:
        return vol.Schema(
            {
                vol.Required(CONF_NAME): str,
                vol.Required(CONF_SENSOR): SENSOR_SELECTOR,
            }
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={CONF_SENSOR: user_input[CONF_SENSOR]},
            )
        return self.async_show_form(step_id="user", data_schema=self._schema())

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(
                self._get_entry(),
                subentry,
                title=user_input[CONF_NAME],
                data={CONF_SENSOR: user_input[CONF_SENSOR]},
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                self._schema(),
                {CONF_NAME: subentry.title, CONF_SENSOR: subentry.data[CONF_SENSOR]},
            ),
        )
