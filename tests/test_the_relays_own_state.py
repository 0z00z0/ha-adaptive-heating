"""What the relay says about itself, read into the decision.

The loop compared what it wanted against its own model and never against the switch, so a command
accepted and ignored left model and reality disagreeing with nothing re-sent, and a command is sent
only on a change — which during a warm-up at full output means hours between commands. The guard's
clock was the loop's own stored time, so a person flipping a wall switch was invisible to it.
"""

from __future__ import annotations

import unittest

from _core import at
from core.loop import HeaterLoop, RelayObservation
from core.reasons import NotHeating
from core.regulation import HoldingBehaviour, Regulation
from core.sensors import SensorReading, read
from core.thermostat import Command, RoomThermostat


def a_reading(temperature: float, minutes: float = 0.0):
    return read(
        [SensorReading("sensor.room", temperature, at(minutes=minutes), at(minutes=minutes))],
        at(minutes=minutes),
    )


class TheRelayStateReachesTheDecisionTests(unittest.TestCase):
    def test_a_room_whose_every_switch_is_silent_says_so_and_commands_none(self) -> None:
        room = RoomThermostat("stue", ["switch.a", "switch.b"])
        room.set_target(21.0, at())
        silent = RelayObservation(None, None)
        answering = RelayObservation(False, at(minutes=-60))

        out = room.evaluate(at(), a_reading(18.0), relays={"switch.a": silent, "switch.b": silent})
        self.assertFalse(out.heating)
        self.assertIs(out.reason, NotHeating.THE_HEATER_IS_NOT_ANSWERING)
        self.assertEqual(out.commands, ())

        # Back on the mesh, the first pass commands it.
        back = room.evaluate(
            at(minutes=1), a_reading(18.0, 1), relays={"switch.a": answering, "switch.b": silent}
        )
        self.assertIn(Command("switch.a", True), back.commands)

    def test_a_relay_that_did_not_take_the_command_is_commanded_again(self) -> None:
        loop = HeaterLoop("switch.panel")
        regulation = Regulation()

        closing = loop.evaluate(at(), 18.0, 21.0, -10.0, regulation)
        self.assertTrue(closing.relay_closed)
        self.assertTrue(closing.changed)

        # The switch reports itself open a full guard later: the command was accepted and ignored.
        again = loop.evaluate(
            at(minutes=6),
            18.0,
            21.0,
            -10.0,
            regulation,
            observed=RelayObservation(False, at(minutes=1)),
        )

        self.assertTrue(again.relay_closed)
        self.assertTrue(again.changed)

    def test_a_relay_that_never_takes_a_command_is_tried_less_often_and_counts_as_not_responding(
        self,
    ) -> None:
        loop = HeaterLoop("switch.panel")
        regulation = Regulation()
        held_off = RelayObservation(False, at(minutes=-60))
        sent: list[float] = []

        for minute in range(0, 120):
            decision = loop.evaluate(
                at(minutes=minute), 18.0, 21.0, -10.0, regulation, observed=held_off
            )
            if decision.changed:
                sent.append(minute)

        # The first two a guard apart, then each wait doubles: 5, 10, 20, 40 minutes.
        self.assertEqual([0, 5, 15, 35, 75], sent)
        self.assertEqual(4, loop.untaken)

        # The relay taking it ends the count.
        loop.evaluate(
            at(minutes=121), 18.0, 21.0, -10.0, regulation,
            observed=RelayObservation(True, at(minutes=121)),
        )
        self.assertEqual(0, loop.untaken)

    def test_a_switch_whose_state_is_unknown_is_never_fought(self) -> None:
        """Upstream's first guard: an unavailable relay is left alone rather than corrected."""
        loop = HeaterLoop("switch.panel")
        regulation = Regulation()

        loop.evaluate(at(), 18.0, 21.0, -10.0, regulation)

        quiet = loop.evaluate(
            at(minutes=6),
            18.0,
            21.0,
            -10.0,
            regulation,
            observed=RelayObservation(None, None),
        )

        self.assertTrue(quiet.relay_closed)
        self.assertFalse(quiet.changed)

    def test_a_heater_that_takes_no_command_is_counted_as_not_responding(self) -> None:
        thermostat = RoomThermostat("stue", ["switch.stue"])
        thermostat.set_target(21.0, at())
        held_off = {"switch.stue": RelayObservation(False, at(minutes=-60))}

        for minute in (0, 6, 7):
            thermostat.evaluate(
                at(minutes=minute), a_reading(18.0, minute), outdoor=-10.0, relays=held_off
            )

        self.assertEqual(1, thermostat.heaters_not_answering)

    def test_a_heater_found_on_in_a_room_that_heats_nothing_is_switched_off(self) -> None:
        thermostat = RoomThermostat("stue", ["switch.stue"])
        thermostat.set_target(21.0, at())
        thermostat.switch_off(at())

        stopped = thermostat.evaluate(
            at(),
            a_reading(18.0),
            outdoor=-10.0,
            relays={"switch.stue": RelayObservation(True, at(minutes=-30))},
        )

        self.assertFalse(stopped.heating)
        self.assertEqual(stopped.commands, (Command("switch.stue", False),))


class TheGuardsClockComesFromTheSwitchTests(unittest.TestCase):
    def test_a_wall_switch_flipped_by_hand_holds_the_guard(self) -> None:
        loop = HeaterLoop("switch.panel")
        regulation = Regulation(behaviour=HoldingBehaviour.BAND, band=0.5)

        # Nothing this loop did: the switch moved a minute ago and the loop has never commanded it.
        held = loop.evaluate(
            at(),
            22.0,
            21.0,
            0.0,
            regulation,
            observed=RelayObservation(True, at(minutes=-1)),
        )

        self.assertTrue(held.relay_closed)
        self.assertTrue(held.held_by_the_relay_guard)
        self.assertFalse(held.changed)

    def test_the_guard_lets_go_once_the_switchs_own_stamp_has_passed(self) -> None:
        loop = HeaterLoop("switch.panel")
        regulation = Regulation(behaviour=HoldingBehaviour.BAND, band=0.5)

        let_go = loop.evaluate(
            at(),
            22.0,
            21.0,
            0.0,
            regulation,
            observed=RelayObservation(True, at(minutes=-6)),
        )

        self.assertFalse(let_go.relay_closed)
        self.assertTrue(let_go.changed)


if __name__ == "__main__":
    unittest.main()
