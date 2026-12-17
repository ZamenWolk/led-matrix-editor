"""Config + options flow."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME
from homeassistant.core import callback

from .const import (
    CONF_EXTRA_FONT_DIR,
    CONF_FRAME_DELAY,
    CONF_FRAME_TOPIC,
    CONF_HEIGHT,
    CONF_RESEND,
    CONF_QOS,
    CONF_STATUS_TOPIC,
    CONF_WIDTH,
    DEFAULT_FRAME_DELAY,
    DEFAULT_FRAME_TOPIC,
    DEFAULT_HEIGHT,
    DEFAULT_QOS,
    DEFAULT_STATUS_TOPIC,
    DEFAULT_WIDTH,
    DOMAIN,
)

OPTION_KEYS = (
    CONF_FRAME_TOPIC,
    CONF_STATUS_TOPIC,
    CONF_QOS,
    CONF_FRAME_DELAY,
    CONF_RESEND,
    CONF_EXTRA_FONT_DIR,
)


def _options_schema(d: dict[str, Any]) -> dict:
    return {
        vol.Required(CONF_FRAME_TOPIC, default=d.get(CONF_FRAME_TOPIC, DEFAULT_FRAME_TOPIC)): str,
        vol.Optional(CONF_STATUS_TOPIC, default=d.get(CONF_STATUS_TOPIC, DEFAULT_STATUS_TOPIC)): str,
        vol.Required(CONF_QOS, default=d.get(CONF_QOS, DEFAULT_QOS)): vol.In([0, 1, 2]),
        vol.Required(CONF_FRAME_DELAY, default=d.get(CONF_FRAME_DELAY, DEFAULT_FRAME_DELAY)): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=2000)
        ),
        vol.Required(CONF_RESEND, default=d.get(CONF_RESEND, True)): bool,
        vol.Optional(
            CONF_EXTRA_FONT_DIR, description={"suggested_value": d.get(CONF_EXTRA_FONT_DIR, "")}
        ): str,
    }


def _validate(user_input: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    topic = user_input.get(CONF_FRAME_TOPIC, "").strip()
    if not topic or "+" in topic or "#" in topic or "\0" in topic or len(topic) > 65535:
        errors[CONF_FRAME_TOPIC] = "invalid_publish_topic"
    status = (user_input.get(CONF_STATUS_TOPIC) or "").strip()
    if status and ("\0" in status or len(status) > 65535):
        errors[CONF_STATUS_TOPIC] = "invalid_subscribe_topic"
    return errors


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    out = {k: user_input[k] for k in OPTION_KEYS if k in user_input}
    out[CONF_FRAME_TOPIC] = out[CONF_FRAME_TOPIC].strip()
    out[CONF_STATUS_TOPIC] = (out.get(CONF_STATUS_TOPIC) or "").strip()
    out[CONF_EXTRA_FONT_DIR] = (out.get(CONF_EXTRA_FONT_DIR) or "").strip()
    return out


class LedPlaylistConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        d = user_input or {}
        if user_input is not None:
            errors = _validate(user_input)
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={CONF_WIDTH: user_input[CONF_WIDTH], CONF_HEIGHT: user_input[CONF_HEIGHT]},
                    options=_clean(user_input),
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default=d.get(CONF_NAME, "LED Display")): str,
                vol.Required(CONF_WIDTH, default=d.get(CONF_WIDTH, DEFAULT_WIDTH)): vol.All(
                    vol.Coerce(int), vol.Range(min=8, max=512)
                ),
                vol.Required(CONF_HEIGHT, default=d.get(CONF_HEIGHT, DEFAULT_HEIGHT)): vol.All(
                    vol.Coerce(int), vol.Range(min=8, max=512)
                ),
                **_options_schema(d),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> OptionsFlow:
        return LedPlaylistOptionsFlow()


class LedPlaylistOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _validate(user_input)
            if not errors:
                return self.async_create_entry(data=_clean(user_input))
        current = user_input or {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(_options_schema(current)), errors=errors
        )
