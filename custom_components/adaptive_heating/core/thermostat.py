"""One room's thermostat: what it holds, what it commands, and what it stops commanding."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from .card import PRESETS
from .defaults import STANDARD, Defaults
from .freshness import FreshnessRecord
from .loop import HeaterLoop, LoopDecision, RelayObservation, Stage
from .power import PowerWatch
from .reasons import Fault, NotHeating, Refused
from .regulation import (
    ROOM_SLOTS,
    BandLearning,
    HoldingBehaviour,
    Regulation,
    RoomType,
    SlowModel,
    Switched,
)
from .sensors import NO_READING, RoomReading
from .setpoint import HEAT, SetpointLoop, ThermostatObservation, is_a_thermostat
from .slow import DECISION_INTERVAL, FLOOR_CUT_BELOW_LIMIT, SlowRoom
from .warmup import TimedHold, WarmingRate, WarmUp, WarmUpOutcome, plan


def _is_on(loop: HeaterLoop | SetpointLoop) -> bool:
    if isinstance(loop, SetpointLoop):
        return loop.observed.mode == HEAT
    return loop.relay_closed


def _answers(seen: RelayObservation | ThermostatObservation | None) -> bool:
    if isinstance(seen, ThermostatObservation):
        return seen.answering
    return seen is not None and seen.closed is not None


BOOST = "boost"


class BoostChange(StrEnum):
    START = "start"
    END = "end"


class WindowState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    QUIET = "quiet"


@dataclass(frozen=True, slots=True)
class Command:
    heater_id: str
    closed: bool
    # Only a thermostat underneath is given a number, and only with heat.
    setpoint: float | None = None


@dataclass(frozen=True, slots=True)
class Decision:
    """What the room is holding, what it is doing about it, and what has to be sent."""

    target: float
    heating: bool
    duty: float
    # What the relay was actually held for, against the duty the law asked for.
    delivered: float
    stage: Stage
    reason: NotHeating | None
    commands: tuple[Command, ...]
    resting_on: int
    sensors_in_the_room: int
    reports_a_problem: bool

    # What the relay is actually doing where the guard and the duty disagree, and what the meter says.
    held_by_the_relay_guard: bool = False
    fault: Fault | None = None
    # A room with no switch underneath has no duty outside a blind spell, and publishes none.
    has_a_duty: bool = True


class RoomThermostat:
    def __init__(
        self,
        room_id: str,
        heater_ids: list[str],
        defaults: Defaults = STANDARD,
        no_reading_at_all: bool = False,
    ) -> None:
        self.room_id = room_id
        self._defaults = defaults
        # A room set up with no sensor of its own and no neighbour to borrow from. It follows from the
        # setup and never from a sensor going quiet, which is a fault and this is not.
        self.no_reading_at_all = no_reading_at_all
        self.switched_on = True
        # Every starting value is the cold one, and no restart lands on a warmer setting.
        self.target = defaults.minimum_temperature
        self.target_set_at: datetime | None = None
        # Written only by `set_preset` and `restore`. Nothing in `evaluate` reads or clears it.
        self.preset: str | None = None
        # The add-on weighs a card preset against a hand change by this moment, as it does the target's.
        self.preset_set_at: datetime | None = None
        self.regulation = Regulation()
        self.band_learning = BandLearning(defaults)
        self.warming_rate = WarmingRate(defaults.warming_rate_by_hand, None, False)
        self.warm_up: WarmUp | None = None
        self.hold: TimedHold | None = None
        # The card was switched to heat, which answers for a room with no reading until the app names a mode.
        self.told_on = False
        self.freshness = FreshnessRecord(defaults)
        self.power = PowerWatch(defaults)
        self.reading: RoomReading = NO_READING
        self.window = WindowState.CLOSED
        self.loops: list[HeaterLoop | SetpointLoop] = []
        # Unknown, unavailable or missing at the last evaluation, counted per heater as lighting
        # counts its lamps.
        self.heaters_not_answering = 0
        self.drive(heater_ids)
        self._window_changed_at: datetime | None = None
        self._window_stops_heating = False
        # The heaters a window stop switched off in a room nothing has told on or off. Their own off would
        # otherwise stand for good once the window closes.
        self._on_before_the_window: set[str] = set()
        self._outdoor_seen: list[tuple[datetime, float]] = []
        self._watching: float | None = None
        self._watching_closed = False
        self.last_warm_up: WarmUp | None = None
        self.slow = SlowRoom(defaults)
        self.floor: float | None = None

    def drive(self, heater_ids: list[str]) -> None:
        """Point the room at a heater set, keeping the loop of every heater that stays.

        A loop carries its cycle start and its last change, so rebuilding one that stays would hand
        the relay guard a clean slate. What is underneath follows from the entity's domain and from
        nothing a person is asked.
        """
        if [loop.heater_id for loop in self.loops] == list(heater_ids):
            return
        standing = {loop.heater_id: loop for loop in self.loops}
        cycle = self._defaults.cycle_length.total_seconds()
        self.loops = [
            standing.get(heater_id)
            or (
                SetpointLoop(heater_id, self._defaults) if is_a_thermostat(heater_id) else
                HeaterLoop(
                    heater_id,
                    timedelta(seconds=(cycle * index) / max(1, len(heater_ids))),
                    self._defaults,
                )
            )
            for index, heater_id in enumerate(heater_ids)
        ]

    @property
    def thermostat_minimum(self) -> float | None:
        """The highest `min_temp` among the thermostats underneath; a relay has none."""
        return max(
            (
                loop.observed.minimum
                for loop in self.loops
                if isinstance(loop, SetpointLoop) and loop.observed.minimum is not None
            ),
            default=None,
        )

    # ----- what a person or the planner does to it -------------------------------------------

    def switch_off(self, now: datetime) -> None:
        """Nothing is queued while a thermostat is off, so anything with a time in it ends here."""
        self.switched_on = False
        self.warm_up = None
        self.hold = None

    def switch_on(self, now: datetime) -> None:
        self.switched_on = True
        self.told_on = True

    def set_target(self, temperature: float, at: datetime) -> None:
        """Ends a warm-up that is running. One planned for later still starts on time."""
        self.target = temperature
        self.target_set_at = at
        if self.warm_up is not None and self.warm_up.running(at):
            self.warm_up = None

    def set_preset(self, preset: str, at: datetime) -> None:
        """Held on this room until something writes another: a boundary or a change for the house."""
        self.preset = preset
        self.preset_set_at = at

    def outlet_change(
        self,
        heater_id: str,
        closed: bool,
        at: datetime,
        own_context: bool = False,
        by_an_automation: bool = False,
    ) -> BoostChange | None:
        """What a heater outlet going on or off means for the boost, decided when the change arrives.

        Only a person's change counts: not the room's own command, not an automation's. A change that
        leaves a running boost as it is returns nothing, so its end time stays.
        """
        loop = next(
            (one for one in self.loops if isinstance(one, HeaterLoop) and one.heater_id == heater_id),
            None,
        )
        if loop is None or not self.regulation.commanded_by_the_app:
            return None
        if own_context or by_an_automation or loop.commanded_around(closed, at, self.regulation):
            return None
        if not closed:
            return BoostChange.END if self.preset in (None, BOOST) else None
        if not self.switched_on or self._window_stops_heating or self.preset == BOOST:
            return None
        return BoostChange.START

    def change_boost(self, change: BoostChange, at: datetime) -> None:
        """Starts the boost as one chosen on the card, or ends it and stamps the moment, which survives a restart."""
        if change is BoostChange.START:
            self.set_preset(BOOST, at)
            return
        self.preset = None
        self.preset_set_at = at

    def warm_room_by(
        self, temperature: float, deadline: datetime, now: datetime
    ) -> WarmUp:
        self._refuse_while_off()
        self._refuse_without_a_reading()
        if self._slow and self.regulation.model_learnt:
            starts_at, reaches, short_by = self._model_start(temperature, deadline, now, None)
            self.warm_up = WarmUp(temperature, deadline, starts_at, reaches, short_by)
            return self.warm_up
        self.warm_up = plan(
            temperature, deadline, now, self.reading.temperature, self.warming_rate, self._defaults
        )
        return self.warm_up

    def hold_temperature(self, temperature: float, duration: timedelta, now: datetime) -> TimedHold:
        self._refuse_while_off()
        self._refuse_without_a_reading()
        self.hold = TimedHold(temperature, now + duration)
        return self.hold

    def set_warming_rate(
        self, degrees_per_hour: float | None, measured_at_outdoor: float | None
    ) -> None:
        """No rate at all puts the room back to not measured."""
        self._refuse_without_a_reading()
        if degrees_per_hour is None:
            self.warming_rate = WarmingRate(self._defaults.warming_rate_by_hand, None, False)
            return
        self.warming_rate = WarmingRate(degrees_per_hour, measured_at_outdoor, True)

    def set_regulation(self, **fields: object) -> Regulation:
        # A field this half does not know is ignored rather than refused.
        known = {
            name: value
            for name, value in fields.items()
            if name in Regulation.__dataclass_fields__ and value is not None
        }
        if "behaviour" in known:
            known["behaviour"] = HoldingBehaviour(str(known["behaviour"]))
        if "switched" in known:
            known["switched"] = Switched(str(known["switched"]))
        if "room_type" in known:
            known["room_type"] = RoomType(str(known["room_type"]))
        if "slow_model" in known:
            known["slow_model"] = SlowModel(str(known["slow_model"]))
        # The empty text clears a single-entity slot; a field left out keeps it.
        slots = ("window_sensor", "power_sensor", "neighbour", "outdoor_sensor", "floor_sensor")
        for slot in slots:
            if known.get(slot) == "":
                known[slot] = None
        for slot in ("heaters", "temperature_sensors", "left_out"):
            if slot in known:
                known[slot] = tuple(known[slot])  # type: ignore[call-overload]
        # A call carrying `left_out` describes every room slot, so one it leaves out goes back to
        # discovered, or to none. An omitted field is never sent as null.
        if "left_out" in known:
            for slot in ROOM_SLOTS:
                known.setdefault(slot, None)
        # Before `band`, so a call carrying both ends locked at the typed value.
        learning = fields.get("band_learning")
        if learning is not None:
            self.band_learning.clear()
            if str(learning) == "reset":
                self.band_learning.reset()
        if "band" in known:
            self.band_learning.set(float(known["band"]))  # type: ignore[arg-type]
        if "band" in known or learning is not None:
            known["band"] = self.band_learning.in_force
        self.regulation = replace(self.regulation, **known)  # type: ignore[arg-type]
        return self.regulation

    def return_to_target(self, now: datetime) -> None:
        self.warm_up = None
        self.hold = None

    def _refuse_while_off(self) -> None:
        if not self.switched_on:
            raise Refused(NotHeating.ROOM_IS_SWITCHED_OFF)

    def _refuse_without_a_reading(self) -> None:
        # Solving backwards from a deadline, holding a temperature and measuring a rise all need a
        # number this room can never produce. Accepting one promises what nothing behind it can keep.
        if self.no_reading_at_all:
            raise Refused(NotHeating.THE_ROOM_HAS_NO_READING)

    # ----- what it holds ----------------------------------------------------------------------

    def temperature_it_would_hold(self, now: datetime) -> float:
        """A running warm-up wins outright, an unexpired hold comes next, then the target."""
        if self.warm_up is not None and self.warm_up.running(now):
            return self.warm_up.temperature
        if self.hold is not None and self.hold.unexpired(now):
            return self.hold.temperature
        return self.target

    def note_outdoor(self, temperature: float, at: datetime) -> None:
        self._outdoor_seen.append((at, temperature))
        cutoff = at - self._defaults.coldest_outdoor_window
        self._outdoor_seen = [seen for seen in self._outdoor_seen if seen[0] >= cutoff]

    @property
    def coldest_outdoor_recently(self) -> float | None:
        return min((t for _, t in self._outdoor_seen), default=None)

    @property
    def _slow(self) -> bool:
        # A room with no reading at all can only be switched, whatever type it is given.
        return self.regulation.slow and not self.no_reading_at_all

    def _outdoor_for_the_model(self, outdoor: float | None) -> float:
        if outdoor is not None:
            return outdoor
        if self._outdoor_seen:
            return self._outdoor_seen[-1][1]
        return self._defaults.outdoor_never_seen

    def _relays_closed_share(self) -> float:
        relays = [loop for loop in self.loops if isinstance(loop, HeaterLoop)]
        if not relays:
            return 0.0
        return sum(1.0 for loop in relays if loop.relay_closed) / len(relays)

    # ----- the evaluation ----------------------------------------------------------------------

    def evaluate(
        self,
        now: datetime,
        reading: RoomReading,
        outdoor: float | None = None,
        window: WindowState = WindowState.CLOSED,
        power: float | None = None,
        relays: dict[str, RelayObservation | ThermostatObservation] | None = None,
        floor: float | None = None,
    ) -> Decision:
        # Read before the switches are seen: what the relays held since the last evaluation.
        held = self._relays_closed_share()
        self.reading = reading
        self.floor = floor
        # What each switch says about itself, before anything is decided from it. A room that heats
        # nothing this pass still has to reconcile, or a heater found on stays on.
        for loop in self.loops:
            loop.see((relays or {}).get(loop.heater_id))
        # A relay that answers but takes no command is counted with the ones that do not answer.
        self.heaters_not_answering = sum(
            not _answers((relays or {}).get(loop.heater_id)) or getattr(loop, "untaken", 0) > 0
            for loop in self.loops
        )
        self._forget_a_rate_this_room_cannot_have()
        self._settle_window(now, window)
        self._retire_finished_work(now)
        slow = self._slow
        if slow:
            self.slow.note(now, held, reading.temperature, outdoor, floor, self.regulation)
            self._solve_the_warm_up_again(now, outdoor)

        target = self.temperature_it_would_hold(now)
        self._note_power(now, target, power)
        # Dropping the outdoor term leaves the room below its target, so the coldest figure the
        # room knows stands in for a reading it has not got.
        effective_outdoor = outdoor if outdoor is not None else self.coldest_outdoor_recently

        if not self.switched_on:
            self._on_before_the_window.clear()
            return self._stop(now, target, NotHeating.ROOM_IS_SWITCHED_OFF)
        if self._window_stops_heating:
            if self.no_reading_at_all and self.regulation.switched is None:
                self._on_before_the_window |= {loop.heater_id for loop in self.loops if _is_on(loop)}
            return self._stop(now, target, NotHeating.WINDOW_IS_OPEN)

        at_full_output = (
            self.warm_up is not None
            and self.warm_up.running(now)
            and (reading.temperature is None or reading.temperature < self.warm_up.temperature)
        )
        regulation = replace(self.regulation, band=self.band_learning.in_force)
        if self.no_reading_at_all and self.told_on and regulation.switched is None:
            regulation = replace(regulation, switched=Switched.ON)
        self._on_before_the_window -= {loop.heater_id for loop in self.loops if _is_on(loop)}
        if regulation.switched is not None:
            self._on_before_the_window.clear()
        loop_target = target
        paced: tuple[float, Stage] | None = None
        floor_cut = False
        if slow:
            regulation, loop_target, at_full_output, paced, floor_cut = self._slow_plan(
                now, reading, target, effective_outdoor, at_full_output
            )

        decisions: list[LoopDecision] = []
        commands: list[Command] = []
        silent = self._no_heater_answers(relays or {})
        for loop in self.loops:
            if silent and isinstance(loop, HeaterLoop):
                # A command now is lost and counts as one the relay did not take.
                decision = LoopDecision(
                    False, 0.0, 0.0, Stage.NOT_HEATING, NotHeating.THE_HEATER_IS_NOT_ANSWERING,
                    False, False,
                )
            elif paced is not None and isinstance(loop, HeaterLoop):
                decision = loop.evaluate(
                    now, reading.temperature, loop_target, effective_outdoor, regulation, paced=paced
                )
            else:
                decision = loop.evaluate(
                    now,
                    reading.temperature,
                    loop_target,
                    effective_outdoor,
                    replace(regulation, switched=Switched.ON)
                    if loop.heater_id in self._on_before_the_window
                    and self.window is not WindowState.OPEN
                    else regulation,
                    at_full_output,
                    self.no_reading_at_all,
                )
            decisions.append(decision)
            if decision.changed:
                commands.append(self._command(loop, decision))

        # The band, the duty and the guard belong to relays, and a thermostat reaches none of them.
        on_relays = [
            decision
            for loop, decision in zip(self.loops, decisions, strict=True)
            if isinstance(loop, HeaterLoop)
        ]
        # A Slow room's band is the widest there is, and learning it narrower would undo that.
        if not slow:
            self._watch_the_drift(reading.temperature, target, on_relays)
        # A blind thermostat runs the relay's fallback, so it has a duty for as long as that lasts.
        with_a_duty = on_relays + [
            decision
            for loop, decision in zip(self.loops, decisions, strict=True)
            if isinstance(loop, SetpointLoop) and decision.stage is Stage.REPEATING_THE_HOLDING_DUTY
        ]

        heating = any(decision.relay_closed for decision in decisions)
        duty = max((decision.duty for decision in with_a_duty), default=0.0)
        delivered = max((decision.delivered for decision in with_a_duty), default=0.0)
        stage = decisions[0].stage if decisions else Stage.NOT_HEATING
        reason = None if heating else self._why_not(reading, decisions, floor_cut)
        return Decision(
            target,
            heating,
            duty,
            delivered,
            stage,
            reason,
            tuple(commands),
            reading.resting_on,
            reading.sensors_in_the_room,
            self._reports_a_problem(reading),
            any(decision.held_by_the_relay_guard for decision in decisions),
            self.power.fault,
            bool(with_a_duty) or not self.loops,
        )

    def _slow_plan(
        self,
        now: datetime,
        reading: RoomReading,
        target: float,
        outdoor: float | None,
        at_full_output: bool,
    ) -> tuple[Regulation, float, bool, tuple[float, Stage] | None, bool]:
        """A Slow room's relays: the regulation, the target, full output, a share and a floor cut."""
        regulation = self.regulation
        floor = self.floor if regulation.floor_limited else None
        floor_lost = regulation.floor_limited and floor is None
        floor_cut = floor is not None and floor >= (
            float(regulation.floor_limit) - FLOOR_CUT_BELOW_LIMIT  # type: ignore[arg-type]
        )
        if not regulation.model_learnt:
            band = replace(
                regulation, behaviour=HoldingBehaviour.BAND, band=self._defaults.band_ceiling
            )
            # Nothing says how warm the floor runs, so it is heated no further than the away temperature.
            loop_target = min(target, regulation.away_temperature) if floor_lost else target
            paced = (0.0, Stage.BAND) if floor_cut else None
            return band, loop_target, at_full_output and not floor_lost, paced, floor_cut
        warming = self.warm_up is not None and self.warm_up.running(now)
        share = self.slow.decide(
            now,
            reading.temperature,
            floor,
            self._outdoor_for_the_model(outdoor),
            target,
            warming,
            regulation,
        )
        stage = (
            Stage.FULL_OUTPUT if share.full_output
            else Stage.FEED_FORWARD if share.blind
            else Stage.PACING
        )
        duty = share.share
        if floor_cut:
            self.slow.cut()
            duty = 0.0
        return regulation, target, False, (duty, stage), floor_cut

    def _solve_the_warm_up_again(self, now: datetime, outdoor: float | None) -> None:
        """A Slow room's start moves with the predicted air until the warm-up has started."""
        warm_up = self.warm_up
        if (
            warm_up is None
            or not self.regulation.model_learnt
            or warm_up.finished(now)
            or self.slow.warm_up_started_for == warm_up.deadline
            or not self.slow.due(now)
        ):
            return
        warm_up.starts_at, warm_up.reaches, warm_up.short_by = self._model_start(
            warm_up.temperature,
            warm_up.deadline,
            now,
            outdoor if outdoor is not None else self.coldest_outdoor_recently,
        )

    def _model_start(
        self, temperature: float, deadline: datetime, now: datetime, outdoor: float | None
    ) -> tuple[datetime, float | None, float | None]:
        """A start is taken only at a decision. Until then it stays a decision away, so it cannot slip in between."""
        starts_at, reaches, short_by = self.slow.warm_up_start(
            temperature,
            deadline,
            now,
            self.slow.ahead(self.reading.temperature, self.regulation),
            self._outdoor_for_the_model(outdoor),
            self.regulation.for_warm_ups,
        )
        if starts_at <= now:
            self.slow.warm_up_started_for = deadline
        else:
            starts_at = max(starts_at, now + DECISION_INTERVAL)
        return starts_at, reaches, short_by

    @staticmethod
    def _command(loop: HeaterLoop | SetpointLoop, decision: LoopDecision) -> Command:
        if isinstance(loop, SetpointLoop):
            heat, setpoint = loop.command()
            return Command(loop.heater_id, heat, setpoint)
        return Command(loop.heater_id, decision.relay_closed)

    def _forget_a_rate_this_room_cannot_have(self) -> None:
        """A room that can never measure a rise must not report one.

        The refusal stops a new one arriving, and a room told a rate before that refusal existed
        cannot be corrected by the same action. This clears it on the next ordinary evaluation, so a
        room already in that state is reached without waiting for anything.
        """
        if self.no_reading_at_all and self.warming_rate.measured:
            self.warming_rate = WarmingRate(self._defaults.warming_rate_by_hand, None, False)

    def _note_power(self, now: datetime, target: float, power: float | None) -> None:
        """The meter is read against what the relay has been doing since the last evaluation."""
        room = self.reading.temperature
        below = None if self.no_reading_at_all or room is None else room < target

        self.power.observe(now, any(loop.relay_closed for loop in self.loops), below, power)

    def _stop(self, now: datetime, target: float, reason: NotHeating) -> Decision:
        commands = [
            Command(loop.heater_id, False)
            for loop in self.loops
            if loop.open_once(now).changed
        ]
        has_a_duty = any(isinstance(loop, HeaterLoop) for loop in self.loops) or not self.loops
        return Decision(
            target,
            False,
            0.0,
            0.0,
            Stage.NOT_HEATING,
            reason,
            tuple(commands),
            self.reading.resting_on,
            self.reading.sensors_in_the_room,
            self._reports_a_problem(self.reading),
            False,
            self.power.fault,
            has_a_duty,
        )

    def _why_not(
        self, reading: RoomReading, decisions: list[LoopDecision], floor_cut: bool = False
    ) -> NotHeating:
        if any(decision.held_by_the_relay_guard for decision in decisions):
            return NotHeating.RELAY_GUARD_IS_HOLDING
        if floor_cut:
            return NotHeating.FLOOR_AT_ITS_LIMIT
        if any(d.reason is NotHeating.THE_HEATER_IS_NOT_ANSWERING for d in decisions):
            return NotHeating.THE_HEATER_IS_NOT_ANSWERING
        # A room with no reading at all is not missing one: the mode simply says off.
        if self.no_reading_at_all:
            return NotHeating.THE_MODE_SAYS_OFF
        if not reading.has_a_temperature:
            return NotHeating.NO_TEMPERATURE_READING
        # A room waiting out the off-phase of its cycle is normal, and the loop is the only thing
        # that knows it. Re-deriving the word here is what published "At temperature" at the cabin.
        if any(decision.reason is NotHeating.PACING_THE_CYCLE for decision in decisions):
            return NotHeating.PACING_THE_CYCLE
        return NotHeating.AT_TEMPERATURE

    def _reports_a_problem(self, reading: RoomReading) -> bool:
        # A switched-off room is the owner's act, so it is left out of every report that names a
        # room as having a problem. This is the only place that decides it.
        if not self.switched_on:
            return False
        if self._a_thermostat_is_not_answering():
            return True
        # A room that never had a reading is not a room that lost one. Reporting the absence would
        # name that room for ever, and there is nothing to go and look at.
        if self.no_reading_at_all:
            return self.power.fault is not None
        if self.regulation.floor_limited and self.floor is None:
            return True
        return bool(reading.left_out) or not reading.has_a_temperature or self.power.fault is not None

    def _no_heater_answers(
        self, relays: dict[str, RelayObservation | ThermostatObservation]
    ) -> bool:
        return bool(self.loops) and all(
            loop.heater_id in relays and not _answers(relays[loop.heater_id])
            for loop in self.loops
        )

    def _a_thermostat_is_not_answering(self) -> bool:
        return any(
            isinstance(loop, SetpointLoop) and not loop.observed.answering for loop in self.loops
        )

    def _settle_window(self, now: datetime, window: WindowState) -> None:
        # A sensor that went quiet while it last said open would otherwise hold the room cold for
        # as long as it stayed silent.
        if window is WindowState.QUIET:
            self.window = window
            self._window_stops_heating = False
            self._window_changed_at = None
            return
        if window is not self.window:
            self.window = window
            self._window_changed_at = now
        if self._window_changed_at is None:
            return
        since = now - self._window_changed_at
        if window is WindowState.OPEN and since >= self.regulation.window_delay:
            self._window_stops_heating = True
        elif window is WindowState.CLOSED and since >= self.regulation.window_delay:
            self._window_stops_heating = False

    def _retire_finished_work(self, now: datetime) -> None:
        if self.hold is not None and not self.hold.unexpired(now):
            self.hold = None
        warm_up = self.warm_up
        if warm_up is not None and warm_up.finished(now):
            room = self.reading.temperature
            if room is not None and room + 1e-9 >= warm_up.temperature:
                warm_up.outcome = WarmUpOutcome.MET
                warm_up.missed_by = 0.0
            else:
                warm_up.outcome = WarmUpOutcome.MISSED
                warm_up.missed_by = (
                    None if room is None else round(warm_up.temperature - room, 3)
                )
            self.warm_up = None
            self.last_warm_up = warm_up

    def _watch_the_drift(
        self, room: float | None, target: float, decisions: list[LoopDecision]
    ) -> None:
        if room is None or not decisions or self.band_learning.locked:
            return
        changed = decisions[0].changed
        if not changed:
            if self._watching is not None:
                self._watching = (
                    min(self._watching, room) if self._watching_closed
                    else max(self._watching, room)
                )
            return
        if self._watching is not None:
            self.band_learning.observe(self._watching - target)
        self._watching = room
        self._watching_closed = decisions[0].relay_closed

    # ----- what survives a restart ---------------------------------------------------------------

    def as_dict(self) -> dict[str, object]:
        return {
            "switched_on": self.switched_on,
            "told_on": self.told_on,
            "target": self.target,
            "target_set_at": None if self.target_set_at is None else self.target_set_at.isoformat(),
            "preset": self.preset,
            "preset_set_at": None if self.preset_set_at is None else self.preset_set_at.isoformat(),
            "regulation": self.regulation.as_dict(),
            "band_learning": self.band_learning.as_dict(),
            "warming_rate": {
                "degrees_per_hour": self.warming_rate.degrees_per_hour,
                "measured_at_outdoor": self.warming_rate.measured_at_outdoor,
                "measured": self.warming_rate.measured,
            },
            "warm_up": None if self.warm_up is None else self.warm_up.as_dict(),
            "hold": None if self.hold is None else self.hold.as_dict(),
            "freshness": self.freshness.as_dict(),
            "loops": {loop.heater_id: loop.as_dict() for loop in self.loops},
            "outdoor_seen": [[at.isoformat(), value] for at, value in self._outdoor_seen],
            "slow": self.slow.as_dict(),
            "on_before_the_window": sorted(self._on_before_the_window),
        }

    def restore(self, stored: dict[str, object] | None, now: datetime) -> None:
        """Come back on what was written down, and never on something warmer."""
        if not stored:
            return
        self.switched_on = bool(stored.get("switched_on", True))
        self.told_on = bool(stored.get("told_on", False))
        self._on_before_the_window = set(stored.get("on_before_the_window") or ())  # type: ignore[call-overload]
        written = stored.get("target")
        if written is not None:
            with suppress(TypeError, ValueError):
                self.target = float(written)  # type: ignore[arg-type]
        set_at = stored.get("target_set_at")
        if set_at is not None:
            try:
                self.target_set_at = datetime.fromisoformat(str(set_at))
            except ValueError:
                self.target_set_at = None
        preset = stored.get("preset")
        self.preset = preset if preset in PRESETS else None
        # The stamp stays without a preset: a boost ended manually is told apart from one never stamped by it.
        preset_set_at = stored.get("preset_set_at")
        if preset_set_at is not None:
            with suppress(ValueError):
                self.preset_set_at = datetime.fromisoformat(str(preset_set_at))
        self.regulation = Regulation.from_dict(stored.get("regulation"))  # type: ignore[arg-type]
        self.band_learning = BandLearning.from_dict(
            stored.get("band_learning"), self._defaults  # type: ignore[arg-type]
        )
        rate = stored.get("warming_rate")
        if isinstance(rate, dict):
            with suppress(KeyError, TypeError, ValueError):
                self.warming_rate = WarmingRate(
                    float(rate["degrees_per_hour"]),
                    None if rate.get("measured_at_outdoor") is None
                    else float(rate["measured_at_outdoor"]),
                    bool(rate.get("measured", False)),
                )
        self.freshness = FreshnessRecord.from_dict(
            stored.get("freshness"), self._defaults  # type: ignore[arg-type]
        )
        self.freshness.prune(now)
        loops = stored.get("loops")
        if isinstance(loops, dict):
            for loop in self.loops:
                loop.restore(loops.get(loop.heater_id))
        self.slow = SlowRoom.from_dict(stored.get("slow"), self._defaults)
        seen = stored.get("outdoor_seen")
        if isinstance(seen, list):
            for entry in seen:
                try:
                    self.note_outdoor(float(entry[1]), datetime.fromisoformat(str(entry[0])))
                except (IndexError, TypeError, ValueError):
                    continue

        # A hold that ran out while the system was down reads as expired, and a warm-up whose
        # deadline passed while it was down is over rather than resumed late.
        hold = TimedHold.from_dict(stored.get("hold"))  # type: ignore[arg-type]
        self.hold = hold if hold is not None and hold.unexpired(now) else None
        warm_up = WarmUp.from_dict(stored.get("warm_up"))  # type: ignore[arg-type]
        self.warm_up = warm_up if warm_up is not None and not warm_up.finished(now) else None
