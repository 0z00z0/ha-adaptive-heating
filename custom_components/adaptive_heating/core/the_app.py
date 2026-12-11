"""Which installed app is Adaptive Heating's own.

The Supervisor prefixes an app's slug with a hash of the repository it came from, so the slug differs
per installation and is found, never written down.
"""

from __future__ import annotations

from collections.abc import Iterable

APP_SLUG = "adaptive_heating"


def the_apps_slug(installed: Iterable[str]) -> str | None:
    """The slug of the installed Adaptive Heating app, or None where it is not installed."""
    for slug in installed:
        if slug == APP_SLUG or slug.endswith(f"_{APP_SLUG}"):
            return slug
    return None
