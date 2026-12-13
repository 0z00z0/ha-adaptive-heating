"""The dashboard card: its script, loaded on every dashboard, and the app's slug it asks for."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN, INTEGRATION_VERSION
from .core.the_app import the_apps_slug

SCRIPT = Path(__file__).parent / "frontend" / "adaptive-heating-room-card.js"
URL = f"/{DOMAIN}/adaptive-heating-room-card.js"

_LOGGER = logging.getLogger(__name__)
_told_no_list = False


async def async_register_the_card(hass: HomeAssistant) -> None:
    await hass.http.async_register_static_paths([StaticPathConfig(URL, str(SCRIPT), False)])
    # The version in the address makes a browser fetch the script again after an update.
    add_extra_js_url(hass, f"{URL}?v={INTEGRATION_VERSION}")
    websocket_api.async_register_command(hass, websocket_the_app)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/app"})
@callback
def websocket_the_app(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The app's slug, or None without a Supervisor or without the app."""
    connection.send_result(msg["id"], {"slug": the_apps_slug(_installed(hass))})


def _installed(hass: HomeAssistant) -> list[str]:
    global _told_no_list
    try:
        from homeassistant.components.hassio import get_addons_list
    except ImportError:
        if not _told_no_list:
            _told_no_list = True
            _LOGGER.warning("This Home Assistant offers no list of apps, so the card cannot find the app")
        return []
    listed = get_addons_list(hass)
    # None until the Supervisor's list has loaded, and on an installation without one.
    if listed is None:
        return []
    return [addon["slug"] for addon in listed]
