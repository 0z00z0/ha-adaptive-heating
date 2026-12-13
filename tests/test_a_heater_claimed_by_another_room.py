"""Two rooms naming one heater, which nothing refused.

Measured: two entries holding at different duties, each with its own loop over one relay, send 384
commands a day against the 192 a single loop sends, and 96 of 191 gaps between commands are shorter
than the five-minute guard, the shortest being nothing at all. Each loop counts only its own
changes, so the contact protection is defeated outright.
"""

from __future__ import annotations

import json
import unittest

from _core import COMPONENT
from core.reasons import REFUSAL_WORDS, NotHeating
from core.setup import driven_elsewhere, heater_already_claimed, one_of_our_rooms


class AHeaterBelongsToOneRoomTests(unittest.TestCase):
    def test_a_heater_another_integrations_thermostat_names_is_reported_and_no_other(self) -> None:
        generic = {"name": "Panel", "heater": "switch.panel", "target_sensor": "sensor.stue"}
        better = {"heater": [{"trv": "climate.trv", "integration": "zha"}]}

        self.assertEqual(
            driven_elsewhere(
                ["switch.panel", "switch.oven", "climate.trv"], [generic, better, "switch.hall", None]
            ),
            ("switch.panel", "climate.trv"),
        )

    def test_a_heater_another_room_already_drives_is_refused_and_names_that_room(self) -> None:
        taken = heater_already_claimed(
            ["switch.panel", "switch.oven"],
            {"toalett": ["switch.panel"], "stue": ["switch.stue"]},
        )

        self.assertEqual(taken, ("switch.panel", "toalett"))

    def test_a_heater_no_other_room_drives_is_accepted(self) -> None:
        self.assertIsNone(
            heater_already_claimed(
                ["switch.oven"], {"toalett": ["switch.panel"], "stue": ["switch.stue"]}
            )
        )

    def test_a_room_keeping_its_own_heaters_is_not_refused_against_itself(self) -> None:
        """Changing a room must not read the room's own heaters as somebody else's."""
        rooms = {"toalett": ["switch.panel"], "stue": ["switch.stue"]}
        without_itself = {room: heaters for room, heaters in rooms.items() if room != "toalett"}

        self.assertIsNone(heater_already_claimed(["switch.panel"], without_itself))

    def test_the_same_heater_twice_in_one_room_is_not_a_clash(self) -> None:
        self.assertIsNone(heater_already_claimed(["switch.panel", "switch.panel"], {}))

    def test_one_of_this_integrations_own_thermostats_is_refused_as_a_heater(self) -> None:
        platforms = {"climate.stue": "adaptive_heating", "climate.panel": "generic_thermostat"}

        self.assertEqual(
            one_of_our_rooms(["climate.panel", "climate.stue"], platforms, "adaptive_heating"),
            "climate.stue",
        )
        self.assertIsNone(one_of_our_rooms(["climate.panel"], platforms, "adaptive_heating"))


class TheWordsTheHouseIsSetUpWithTests(unittest.TestCase):
    """One entry, one picker step, and field words short enough to read on a card."""

    def test_only_the_first_setup_asks_for_the_label_and_every_step_in_short_words(self) -> None:
        asked = {
            "rooms": {"label", "heaters", "temperature_sensors", "replace_thermostats"},
            "rooms_labelled": {"heaters", "temperature_sensors", "replace_thermostats"},
            "reconfigure_rooms": {"heaters", "temperature_sensors", "replace_thermostats"},
        }
        for name in ("strings.json", "translations/en.json", "translations/nb.json"):
            words = json.loads((COMPONENT / name).read_text(encoding="utf-8"))
            self.assertNotIn("options", words, name)
            for step_id, fields in asked.items():
                step = words["config"]["step"][step_id]
                self.assertEqual(set(step["data"]), fields, name)
                # Short by design: a label, not prose.
                for sentence in step["data_description"].values():
                    self.assertLess(len(sentence), 90, name)

    def test_the_refusal_a_named_heater_set_meets_is_short(self) -> None:
        sentence = REFUSAL_WORDS[NotHeating.THE_HEATER_BELONGS_TO_ANOTHER_ROOM]

        self.assertLess(len(sentence), 70)


if __name__ == "__main__":
    unittest.main()
