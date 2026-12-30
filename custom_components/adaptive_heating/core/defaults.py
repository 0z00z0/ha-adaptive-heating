"""Every number the integration chooses rather than derives, in one place.

The figures shared with the planner are mirrored from `PlannerDefaults` in
`adaptive_heating/addon/src/AdaptiveHeating.Planner/`. The two copies drift, and a change to one
is carried to the other by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True, slots=True)
class Defaults:
    """Values shared with the planner."""

    sensor_freshness: timedelta = timedelta(hours=4)
    stuck_reading: timedelta = timedelta(hours=6)
    sensor_spread: float = 2.0
    band_starting_value: float = 0.5
    band_ceiling: float = 1.0
    agreements_before_relaxing: int = 5
    warm_up_planning_fraction: float = 0.8
    outdoor_term_per_degree: float = 0.005

    # Everything below is chosen, not measured.
    cycle_length: timedelta = timedelta(minutes=15)
    shortest_cycle_length: timedelta = timedelta(minutes=1)
    full_output_below: float = 1.5
    shortest_time_between_relay_changes: timedelta = timedelta(minutes=5)
    # A change at an outlet this soon after the room's own command to it is the command's echo, whichever
    # way it went. A matching change stays the room's own for a whole relay guard.
    own_command_echo: timedelta = timedelta(seconds=10)
    # A relay that takes no command waits at most 2**4 guard periods, 80 minutes, between tries.
    relay_backoff_doublings: int = 4
    window_delay: timedelta = timedelta(minutes=2)
    freshness_record_retention: timedelta = timedelta(days=7)
    coldest_outdoor_window: timedelta = timedelta(days=1)

    # Applied while no outdoor reading has ever been seen. Cold, so the room fires harder than it
    # needs rather than settling below its target.
    outdoor_never_seen: float = -10.0

    minimum_temperature: float = 2.0
    maximum_temperature: float = 30.0
    temperature_step: float = 0.5

    # The warming rate a room starts on, and reports as not measured until a rise has been seen.
    warming_rate_by_hand: float = 0.5

    remembered_holding_duties: int = 24

    # What a room drives at while every sensor in it is quiet, and for how long a remembered
    # fraction may stand. The fraction is what a room with no history runs, and the window is the stretch the fraction is measured over, so a fraction repeated longer than
    # that
    # window has stopped describing the room.
    blind_last_resort_fraction: float = 0.15
    longest_blind_spell: timedelta = timedelta(hours=24)

    # A room over a thermostat measures its holding share from the device's own heating flag, over a
    # stretch long enough to span the device's own on and off. Its blind off-phase writes the room's
    # away temperature, this house default until the add-on sends the room's own.
    thermostat_holding_window: timedelta = timedelta(hours=1)
    away_temperature: float = 5.0

    # A thermostat underneath is written every pass. Under the 30-second clock, so every clock pass
    # writes and a pass a sensor raised in between does not repeat a write the device already shows.
    setpoint_rewrite_interval: timedelta = timedelta(seconds=25)

    # What a heater's meter has to read before the heater counts as having run, and how long each fault
    # waits. The draw and the ordinary window are stated; the long one, for a room with no reading, is
    # chosen here because a satisfied dial and a heater switched off at the wall look alike.
    power_that_counts_as_running: float = 10.0
    drew_nothing_window: timedelta = timedelta(minutes=15)
    drew_nothing_window_without_a_reading: timedelta = timedelta(hours=6)
    stuck_relay_window: timedelta = timedelta(minutes=15)

    # Ten clock passes with none finished. A pass waiting on a slow heater ends well inside it.
    evaluation_stopped_after: timedelta = timedelta(minutes=5)


STANDARD = Defaults()
