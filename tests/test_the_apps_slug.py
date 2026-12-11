"""The dashboard card finds the app by its slug, which the Supervisor prefixes per repository."""

from __future__ import annotations

import unittest

import _core  # noqa: F401 - puts the component's folder on the path
from core.the_app import the_apps_slug


class TheAppsSlugTests(unittest.TestCase):
    def test_a_repository_app_is_found_under_its_hash(self) -> None:
        self.assertEqual(
            the_apps_slug(["core_ssh", "a1b2c3d4_adaptive_heating"]), "a1b2c3d4_adaptive_heating"
        )

    def test_without_the_app_there_is_no_slug(self) -> None:
        self.assertIsNone(the_apps_slug(["core_ssh", "a1b2c3d4_adaptive_lighting"]))


if __name__ == "__main__":
    unittest.main()
