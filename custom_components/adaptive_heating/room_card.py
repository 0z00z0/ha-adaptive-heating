"""The dashboard card: its script, loaded on every dashboard, and the app's slug it asks for."""

from __future__ import annotations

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
    try:
        from homeassistant.components.hassio import get_addons_list

        installed = [addon["slug"] for addon in get_addons_list(hass)]
    except Exception:  # No Supervisor, or not ready yet: the card says the app is missing.
        installed = []
    connection.send_result(msg["id"], {"slug": the_apps_slug(installed)})
