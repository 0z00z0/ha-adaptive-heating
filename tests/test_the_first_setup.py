"""The setup dialog's two guards: an entity outside any area makes no room, and writing the label
leaves every other label an entity carries."""

from __future__ import annotations

import unittest

import _core  # noqa: F401
from core.setup import (
    every_heater,
    heaters_behind_old_thermostats,
    label_the_setup_offers,
    label_to_reconfigure,
    labels_after_the_call,
    labels_to_write,
    sensors_beside,
    without_an_area,
)


class TheFirstSetupTests(unittest.TestCase):
    def test_an_entity_in_no_area_is_named_and_one_in_an_area_is_not(self) -> None:
        homeless = without_an_area(
            ["switch.panel", "sensor.loose", "switch.nowhere"],
            {"switch.panel": "stue", "sensor.loose": None},
        )

        self.assertEqual(homeless, ["sensor.loose", "switch.nowhere"])

    def test_the_label_joins_the_ones_already_carried_and_an_unticked_entity_keeps_the_rest(
        self,
    ) -> None:
        written = labels_to_write(
            {
                "switch.panel": {"kitchen", "energy"},
                "switch.done": {"heating", "energy"},
                "switch.dropped": {"heating", "energy"},
            },
            "heating",
            ["switch.panel", "switch.done"],
            ["switch.dropped"],
        )

        self.assertEqual(
            written,
            {"switch.panel": {"kitchen", "energy", "heating"}, "switch.dropped": {"energy"}},
        )

    def test_nothing_loses_the_label_unless_it_was_shown_ticked(self) -> None:
        self.assertEqual(
            labels_to_write(
                {"switch.panel": set(), "switch.other": {"heating"}}, "heating", ["switch.panel"]
            ),
            {"switch.panel": {"heating"}},
        )


class TheLabelRoomsAreFoundByTests(unittest.TestCase):
    """The first setup picks the label, and an add-on with none picked never takes it away."""

    def test_an_add_on_with_no_label_picked_leaves_the_setups_label_in_place(self) -> None:
        stored = {"include_label": "heat", "exclude_label": "adaptive_exclude"}
        sent_nothing = {"exclude_label": "adaptive_exclude"}

        unpicked = labels_after_the_call(stored, sent_nothing, "heating", "adaptive_exclude")
        picked = labels_after_the_call(stored, {"include_label": "varme"}, "heating", "adaptive_exclude")

        self.assertEqual(unpicked["include_label"], "heat")
        self.assertEqual(picked["include_label"], "varme")

    def test_the_label_field_opens_empty_and_an_empty_field_means_the_heating_label(self) -> None:
        existing = ["heat", "heating"]

        self.assertEqual(
            label_the_setup_offers({"include_label": "heat"}, existing, "heating"),
            (None, "heat", False),
        )
        self.assertEqual(label_the_setup_offers({}, existing, "heating"), (None, "heating", True))
        self.assertEqual(label_the_setup_offers({}, ["heat"], "heating"), (None, None, True))

    def test_reconfigure_with_its_label_missing_passes_none_so_heating_is_made(self) -> None:
        self.assertIsNone(label_to_reconfigure("heating", ["varme"]))
        self.assertIsNone(label_to_reconfigure(None, ["heating"]))
        self.assertEqual(label_to_reconfigure("varme", ["varme", "heating"]), "varme")


class EveryHeaterTests(unittest.TestCase):
    def test_only_a_thermostat_or_a_switch_named_or_labelled_as_a_heater_is_ticked(self) -> None:
        # B1, 2026-12-11: 161 ticked, among them phone-camera switches and "Meditasjon aktiv".
        ticked = every_heater(
            [
                ("switch.wiz_socket", "switch", "wiz", "spillrom", "Spillrom - Varmeovn", [], True),
                ("switch.kjokken", "switch", "wiz", "kjokken", "switch.kjokken", ["heating"], True),
                ("switch.panel", "switch", "zha", "bad", "Bad Panel Heater", [], True),
                ("switch.torch", "switch", "android_ip_webcam", "kontor", "Torch", [], False),
                ("switch.socket", "switch", "shelly", "stue", "Stue - stikk", [], True),
                ("input_boolean.meditation", "input_boolean", None, "gym", "Meditasjon", [], True),
                ("switch.varmepumpe", "switch", "wiz", "garasje", "Kontor - Varmepumpe", [], False),
                ("climate.floor", "climate", "zha", "bad", "climate.floor", [], True),
                ("climate.stue", "climate", "adaptive_heating", "stue", "climate.stue", [], True),
                ("switch.loose", "switch", "shelly", None, "Varmeovn", [], True),
                ("light.heat_lamp", "light", "hue", "stue", "Heat lamp", [], True),
            ],
            ("switch", "input_boolean", "climate"),
            "adaptive_heating",
            "heating",
        )

        self.assertEqual(
            ticked, ["climate.floor", "switch.kjokken", "switch.panel", "switch.wiz_socket"]
        )


class OldThermostatTests(unittest.TestCase):
    def test_an_old_thermostat_becomes_its_switch_and_every_one_driving_a_picked_heater_is_replaced(
        self,
    ) -> None:
        # A config-entry and a YAML generic thermostat can drive the same heater.
        old = {
            "climate.generic": "switch.varmeovn",
            "climate.yaml": "switch.varmeovn",
            "climate.spillrom": "switch.spillrom",
            "climate.cooler": None,
        }

        heaters, replaced = heaters_behind_old_thermostats(
            ["climate.generic", "switch.varmeovn", "switch.panel", "climate.cooler", "climate.esp"],
            old,
        )

        self.assertEqual(heaters, ["switch.varmeovn", "switch.panel", "climate.esp"])
        self.assertEqual(replaced, ["climate.generic", "climate.yaml"])


class SensorsBesideTheHeatersTests(unittest.TestCase):
    def test_only_room_air_in_a_ticked_heaters_area_is_ticked(self) -> None:
        # A relay can report its own chip as a temperature.
        ticked = sensors_beside(
            [
                ("sensor.stue_air", "zwave_js", "stue", "Stue - Temperatur", True),
                ("sensor.relay", "shelly", "stue", "Varmeovn Device temperature", True),
                ("sensor.esp_cpu", "esphome", "stue", "ESP CPU temperature", True),
                ("sensor.diagnostic", "mqtt", "stue", "Temperature", False),
                ("sensor.floor", "zwave_js", "bad", "Bad - Gulvtemperatur", True),
                ("sensor.ours", "adaptive_heating", "stue", "Stue", True),
                ("sensor.kitchen_air", "esphome", "kjokken", "Kjøkken - Temperatur", True),
                ("sensor.loose", "esphome", None, "Temperatur", True),
            ],
            ["stue", "bad", None],
            "adaptive_heating",
        )

        self.assertEqual(ticked, ["sensor.stue_air"])


if __name__ == "__main__":
    unittest.main()
