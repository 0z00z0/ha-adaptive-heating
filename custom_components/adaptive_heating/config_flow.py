"""Setting the house up: one entry, and the heaters and sensors that make its rooms."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.climate import DATA_COMPONENT as CLIMATES
from homeassistant.config_entries import ConfigEntryDisabler, ConfigFlow, ConfigFlowResult
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers import selector
from homeassistant.helpers.storage import Store

from .const import DOMAIN, HEATING_LABEL, LABELS_STORAGE_KEY, STORAGE_VERSION
from .core.rooms import HEATER_DOMAINS, SENSOR_DOMAIN, TEMPERATURE
from .core.setup import (
    every_heater,
    heaters_behind_old_thermostats,
    label_the_setup_offers,
    label_to_reconfigure,
    labels_to_write,
    sensors_beside,
    without_an_area,
)

LABEL = "label"
HEATERS = "heaters"
TEMPERATURE_SENSORS = "temperature_sensors"
REPLACE = "replace_thermostats"
# The one software thermostat whose switch can be read, from its entry or its live entity.
OLD_THERMOSTAT_PLATFORM = "generic_thermostat"


class AdaptiveHeatingConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    # Set by "start from every heater": the heaters form opens with every candidate ticked.
    _every = False
    # Every heater and sensor a form has shown ticked. Only one of these can have its tick taken away.
    _shown_ticked: frozenset[str] = frozenset()
    # The old thermostats the form last named. A box ticked over other names consents to nothing.
    _named: list[str] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return self.async_show_menu(step_id="user", menu_options=["rooms", "every_heater"])

    async def async_step_every_heater(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        self._every = True
        return await self.async_step_rooms()

    async def async_step_rooms(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        # Rooms are never stored in the entry. The label written here is what finds them.
        store: Store = Store(self.hass, STORAGE_VERSION, LABELS_STORAGE_KEY)
        stored = await store.async_load() or {}
        existing = [one.label_id for one in lr.async_get(self.hass).async_list_labels()]
        shown, label, choosable = label_the_setup_offers(stored, existing, HEATING_LABEL)
        if not choosable:
            # The add-on already sent a label, and the House tab is where it changes.
            return await self.async_step_rooms_labelled(user_input)
        if user_input is not None:
            label = user_input.get(LABEL) or label

        async def finish(written: str) -> ConfigFlowResult:
            await store.async_save({**stored, "include_label": written})
            return self.async_create_entry(title="Adaptive Heating", data={})

        return await self._pick(
            "rooms", label, user_input, finish, choosable=True, shown=shown
        )

    async def async_step_rooms_labelled(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        stored = await Store(self.hass, STORAGE_VERSION, LABELS_STORAGE_KEY).async_load() or {}

        async def finish(_written: str) -> ConfigFlowResult:
            return self.async_create_entry(title="Adaptive Heating", data={})

        return await self._pick("rooms_labelled", stored["include_label"], user_input, finish)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        house = getattr(self._get_reconfigure_entry(), "runtime_data", None)
        include = getattr(house, "include_label", None)
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["reconfigure_rooms", "reconfigure_every_heater"],
            description_placeholders={LABEL: self._label_name(include or HEATING_LABEL)},
        )

    async def async_step_reconfigure_every_heater(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        self._every = True
        return await self.async_step_reconfigure_rooms()

    async def async_step_reconfigure_rooms(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        # The add-on's House tab owns the label; the picker writes the one rooms are found by.
        include = getattr(getattr(entry, "runtime_data", None), "include_label", None)

        async def finish(_written: str) -> ConfigFlowResult:
            # No reload: the registry listener adds and removes rooms without one.
            return self.async_abort(reason="reconfigure_successful")

        existing = [one.label_id for one in lr.async_get(self.hass).async_list_labels()]
        return await self._pick(
            "reconfigure_rooms",
            label_to_reconfigure(include, existing),
            user_input,
            finish,
        )

    async def _pick(
        self,
        step_id: str,
        label: str | None,
        user_input: dict[str, Any] | None,
        finish: Any,
        choosable: bool = False,
        shown: str | None = None,
    ) -> ConfigFlowResult:
        entities = er.async_get(self.hass)
        own = [one.entity_id for one in entities.entities.values() if one.platform == DOMAIN]
        ticked = {
            HEATERS: sorted(
                one.entity_id
                for one in entities.entities.values()
                if label in one.labels
                and one.domain in HEATER_DOMAINS
                and one.platform != DOMAIN
            ),
            TEMPERATURE_SENSORS: sorted(
                one.entity_id
                for one in entities.entities.values()
                if label in one.labels
                and one.domain == SENSOR_DOMAIN
                and (one.device_class or one.original_device_class) == TEMPERATURE
            ),
        }
        if self._every and user_input is None:
            # Ticked on the form only: nothing is written until the person submits.
            ticked[HEATERS] = every_heater(
                (
                    (
                        one.entity_id,
                        one.domain,
                        one.platform,
                        area,
                        " ".join(
                            filter(None, (one.entity_id, one.name, one.original_name, device_name))
                        ),
                        one.labels,
                        one.hidden_by is None and one.entity_category is None,
                    )
                    for one, area, device_name in self._with_areas(entities)
                ),
                HEATER_DOMAINS,
                DOMAIN,
                label,
            )
        old = self._old_thermostats(entities)
        ticked[HEATERS], replacing = heaters_behind_old_thermostats(ticked[HEATERS], old)
        if self._every and user_input is None:
            beside = sensors_beside(
                (
                    (
                        one.entity_id,
                        one.platform,
                        area,
                        " ".join(
                            filter(None, (one.entity_id, one.name, one.original_name, device_name))
                        ),
                        one.hidden_by is None and one.entity_category is None,
                    )
                    for one, area, device_name in self._with_areas(entities)
                    if one.domain == SENSOR_DOMAIN
                    and (one.device_class or one.original_device_class) == TEMPERATURE
                ),
                self._areas(entities, ticked[HEATERS]).values(),
                DOMAIN,
            )
            ticked[TEMPERATURE_SENSORS] = sorted({*ticked[TEMPERATURE_SENSORS], *beside})
        errors: dict[str, str] = {}
        placeholders = {"entities": "", LABEL: self._label_name(label)}
        if user_input is not None:
            heaters, replacing = heaters_behind_old_thermostats(user_input.get(HEATERS, []), old)
            sensors = list(user_input.get(TEMPERATURE_SENSORS, []))
            picked = heaters + sensors
            homeless = without_an_area(picked, self._areas(entities, picked))
            if not heaters:
                errors[HEATERS] = "no_heater"
            elif homeless:
                errors["base"] = "no_area"
                placeholders["entities"] = ", ".join(self._name(one) for one in homeless)
            elif not replacing or (REPLACE in user_input and replacing == self._named):
                # Made only once the rest is accepted, so a refused form creates nothing.
                written = label or self._the_heating_label()
                self._write(entities, written, picked, ticked)
                if replacing and user_input[REPLACE]:
                    await self._replace(entities, replacing)
                return await finish(written)
            # Otherwise a heater picked now has an old thermostat: the form returns to name it.
            ticked = {HEATERS: heaters, TEMPERATURE_SENSORS: sensors}
        self._shown_ticked = self._shown_ticked.union(ticked[HEATERS], ticked[TEMPERATURE_SENSORS])
        self._named = replacing
        placeholders["thermostats"] = ", ".join(self._name(one) for one in replacing)

        suggested: dict[str, Any] = dict(ticked)
        fields: dict[object, object] = {}
        if choosable:
            fields[vol.Optional(LABEL)] = selector.LabelSelector(selector.LabelSelectorConfig())
            if shown is not None:
                suggested[LABEL] = shown
        schema = vol.Schema(
            {
                **fields,
                vol.Required(HEATERS): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain=list(HEATER_DOMAINS), exclude_entities=own, multiple=True
                    )
                ),
                vol.Optional(TEMPERATURE_SENSORS): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain=SENSOR_DOMAIN, device_class=TEMPERATURE, multiple=True
                    )
                ),
                **(
                    {vol.Optional(REPLACE, default=True): selector.BooleanSelector()}
                    if replacing
                    else {}
                ),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _old_thermostats(self, entities: er.EntityRegistry) -> dict[str, str | None]:
        """Each live software thermostat and the switch it heats with, None where it cools.

        None too where the switch is gone: B1's games room thermostat drives one that is not there.
        """
        climates = self.hass.data.get(CLIMATES)
        old: dict[str, str | None] = {}
        for one in entities.entities.values():
            if one.platform != OLD_THERMOSTAT_PLATFORM or one.disabled_by is not None:
                continue
            live = None if climates is None else climates.get_entity(one.entity_id)
            heater = getattr(live, "heater_entity_id", None)
            cooling = getattr(live, "ac_mode", False)
            entry = (
                None
                if heater or one.config_entry_id is None
                else self.hass.config_entries.async_get_entry(one.config_entry_id)
            )
            if entry is not None:
                heater = entry.options.get("heater")
                cooling = entry.options.get("ac_mode", False)
            if heater:
                gone = self.hass.states.get(heater) is None
                old[one.entity_id] = None if cooling or gone else heater
        return old

    async def _replace(self, entities: er.EntityRegistry, thermostats: list[str]) -> None:
        """Disable each old thermostat. Nothing is deleted, so each can be turned on again."""
        for entity_id in thermostats:
            known = entities.async_get(entity_id)
            if known is None:
                continue
            if known.config_entry_id is not None:
                await self.hass.config_entries.async_set_disabled_by(
                    known.config_entry_id, ConfigEntryDisabler.USER
                )
                continue
            # A YAML entity disabled in the registry runs on until a restart; off stops it now.
            await self.hass.services.async_call(
                "climate",
                "set_hvac_mode",
                {"entity_id": entity_id, "hvac_mode": "off"},
                blocking=True,
            )
            entities.async_update_entity(entity_id, disabled_by=er.RegistryEntryDisabler.USER)

    def _areas(self, entities: er.EntityRegistry, picked: list[str]) -> dict[str, str | None]:
        devices = dr.async_get(self.hass)
        areas: dict[str, str | None] = {}
        for entity_id in picked:
            known = entities.async_get(entity_id)
            if known is None:
                # Not in the registry, so it can carry neither an area nor a label.
                areas[entity_id] = None
                continue
            device = None if known.device_id is None else devices.async_get(known.device_id)
            areas[entity_id] = known.area_id or (None if device is None else device.area_id)
        return areas

    def _with_areas(
        self, entities: er.EntityRegistry
    ) -> list[tuple[er.RegistryEntry, str | None, str | None]]:
        devices = dr.async_get(self.hass)
        found: list[tuple[er.RegistryEntry, str | None, str | None]] = []
        for one in entities.entities.values():
            if one.disabled_by is not None:
                continue
            device = None if one.device_id is None else devices.async_get(one.device_id)
            found.append(
                (
                    one,
                    one.area_id or (None if device is None else device.area_id),
                    None if device is None else device.name_by_user or device.name,
                )
            )
        return found

    def _the_heating_label(self) -> str:
        """The label id of "Heating", made when the house has none."""
        labels = lr.async_get(self.hass)
        known = labels.async_get_label_by_name("Heating")
        return (known or labels.async_create("Heating")).label_id

    def _label_name(self, label: str | None) -> str:
        known = None if label is None else lr.async_get(self.hass).async_get_label(label)
        return label or "" if known is None else known.name

    def _name(self, entity_id: str) -> str:
        state = self.hass.states.get(entity_id)
        return entity_id if state is None else state.name

    def _write(
        self,
        entities: er.EntityRegistry,
        label: str,
        picked: list[str],
        ticked: dict[str, list[str]],
    ) -> None:
        # A label picked on the form can already sit on entities the form never showed: those keep it.
        labelled = ticked[HEATERS] + ticked[TEMPERATURE_SENSORS]
        unticked = [one for one in labelled if one in self._shown_ticked and one not in picked]
        current = {
            one: known.labels
            for one in picked + unticked
            if (known := entities.async_get(one)) is not None
        }
        for entity_id, written in labels_to_write(current, label, picked, unticked).items():
            entities.async_update_entity(entity_id, labels=written)
