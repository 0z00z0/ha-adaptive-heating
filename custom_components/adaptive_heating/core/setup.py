"""What a named heater set is refused for, decided without Home Assistant in the way."""

from __future__ import annotations

from collections.abc import Iterable, Mapping


def heater_already_claimed(
    heaters: Iterable[str], elsewhere: Mapping[str, Iterable[str]]
) -> tuple[str, str] | None:
    """The first heater another room already drives, and which room that is.

    The rooms it is run over are the discovered ones, keyed by area id, each with the heaters it
    actually drives.

    Two rooms over one relay run two loops, each counting only its own changes, so the shortest
    time between relay changes stops protecting anything. Measured at 384 commands a day against
    192, with 96 of 191 gaps inside the guard and the shortest at nothing at all.
    """
    taken = {
        heater: room for room, its_heaters in elsewhere.items() for heater in its_heaters
    }
    for heater in heaters:
        room = taken.get(heater)
        if room is not None:
            return heater, room
    return None


def driven_elsewhere(heaters: Iterable[str], other_setups: Iterable[object]) -> tuple[str, ...]:
    """The heaters another integration's thermostat names anywhere in its own setup."""
    named: set[str] = set()

    def collect(value: object) -> None:
        if isinstance(value, str):
            named.add(value)
        elif isinstance(value, Mapping):
            for inner in value.values():
                collect(inner)
        elif isinstance(value, (list, tuple, set, frozenset)):
            for inner in value:
                collect(inner)

    for setup in other_setups:
        collect(setup)
    return tuple(heater for heater in heaters if heater in named)


def one_of_our_rooms(
    heaters: Iterable[str], platform_of: Mapping[str, str | None], own_platform: str
) -> str | None:
    """The first named heater that is one of this integration's own thermostats, a room itself."""
    for heater in heaters:
        if platform_of.get(heater) == own_platform:
            return heater
    return None


def without_an_area(
    picked: Iterable[str], area_of: Mapping[str, str | None]
) -> list[str]:
    """The picked entities that sit in no area, their own or their device's, so make no room."""
    return [entity_id for entity_id in picked if not area_of.get(entity_id)]


def labels_to_write(
    current: Mapping[str, Iterable[str]],
    label: str,
    picked: Iterable[str],
    unticked: Iterable[str] = (),
) -> dict[str, set[str]]:
    """Each entity's whole label set after the picker, for the entities whose set changes.

    Every other label an entity carries stays. Only an entity the picker showed ticked and is now
    unticked loses the label.
    """
    written: dict[str, set[str]] = {}
    for entity_id in picked:
        before = set(current.get(entity_id, ()))
        if label not in before:
            written[entity_id] = before | {label}
    for entity_id in unticked:
        before = set(current.get(entity_id, ()))
        if label in before and entity_id not in written:
            written[entity_id] = before - {label}
    return written


def labels_after_the_call(
    stored: Mapping[str, str], sent: Mapping[str, str], default_include: str, default_exclude: str
) -> dict[str, str]:
    """Both label ids after a set_labels call.

    An add-on with no label picked sends no include label, and the one the first setup chose stays.
    """
    if "include_label" in sent:
        include = sent["include_label"]
    else:
        include = stored.get("include_label", default_include)
    exclude = sent.get("exclude_label") or default_exclude
    return {"include_label": include, "exclude_label": exclude}


def label_the_setup_offers(
    stored: Mapping[str, str], existing: Iterable[str], default: str
) -> tuple[str | None, str | None, bool]:
    """The label field's starting value, the label id an empty field means, and whether it may be
    changed there.

    A label the add-on already sent is its to change, so the setup shows it and offers no choice.
    The field opens empty: Home Assistant 2026.12 marks a starting value "Unknown item" until its
    label list loads, and never looks again.
    """
    if stored.get("include_label"):
        return None, stored["include_label"], False
    return None, (default if default in set(existing) else None), True


def label_to_reconfigure(include: str | None, existing: Iterable[str]) -> str | None:
    """The label id the reconfigure picker writes, or None where the house has no such label.

    None makes the flow create the "Heating" label rather than write an id no label carries.
    """
    return include if include and include in set(existing) else None


HEATER_WORDS = ("varme", "panelovn", "oljeovn", "heat", "radiator")


def every_heater(
    candidates: Iterable[tuple[str, str, str | None, str | None, str, Iterable[str], bool]],
    heater_domains: Iterable[str],
    own_platform: str,
    label: str | None,
) -> list[str]:
    """Every heater the "start from every heater" choice ticks.

    Each candidate is (entity id, domain, platform, area id, its id, name and device name as one
    text, labels, shown). Shown is false for a hidden, config or diagnostic entity.

    A thermostat is always ticked. A switch or input_boolean needs the label or a heater word in its
    names: B1 had 154 switches in areas, 6 of them shown heaters.
    """
    domains = set(heater_domains)
    return sorted(
        entity_id
        for entity_id, domain, platform, area, names, labels, shown in candidates
        if domain in domains
        and platform != own_platform
        and area
        and shown
        and (
            domain == "climate"
            or (label is not None and label in set(labels))
            or any(word in names.casefold() for word in HEATER_WORDS)
        )
    )


def heaters_behind_old_thermostats(
    picked: Iterable[str], old: Mapping[str, str | None]
) -> tuple[list[str], list[str]]:
    """The picked heaters with each old software thermostat swapped for its switch, each once,
    and the old thermostats that drive any of them.

    `old` maps a software thermostat to the switch it heats with, or None where it cools.
    A cooling one is dropped: it is no heater.
    """
    heaters: list[str] = []
    for entity_id in picked:
        heater = old[entity_id] if entity_id in old else entity_id
        if heater is not None and heater not in heaters:
            heaters.append(heater)
    replaced = sorted(
        thermostat for thermostat, switch in old.items() if switch is not None and switch in heaters
    )
    return heaters, replaced


NOT_ROOM_AIR = (
    "device temperature",
    "chip",
    "cpu",
    "intern",
    "processor",
    "battery",
    "batteri",
    "gulv",
    "floor",
)


def sensors_beside(
    candidates: Iterable[tuple[str, str | None, str | None, str, bool]],
    heater_areas: Iterable[str | None],
    own_platform: str,
) -> list[str]:
    """The temperature sensors the automatic choice ticks: room air in a ticked heater's area.

    Each candidate is (entity id, platform, area id, its id, name and device name as one text,
    shown). A chip, battery or floor reading is no room air.
    """
    areas = {area for area in heater_areas if area}
    return sorted(
        entity_id
        for entity_id, platform, area, names, shown in candidates
        if area in areas
        and shown
        and platform != own_platform
        and not any(word in names.casefold() for word in NOT_ROOM_AIR)
    )
