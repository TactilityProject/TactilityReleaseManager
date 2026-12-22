import unittest

from release_manager import board
from release_manager.state import Run
from tests.test_planner import SHA_BETA, SHA_MAIN, make_state


class BoardTest(unittest.TestCase):
    def test_versions_and_badges(self):
        state = make_state(main="0.9.0", cdn=["apps/beta/0.8/apps.json", "apps/develop/0.8/apps.json"])
        state.tactility.tags = {"v0.8.0-beta.3", "v0.8.0-beta.4", "v0.7.0"}
        state.tactility.drift[("beta", "main")] = 2
        state.tactility.ahead[("main", "beta")] = 5
        state.tactility.runs["main"] = Run(2, "in_progress", "", SHA_MAIN, "")
        firmware, apps = board.rows(state)
        main, beta, stable = firmware.cells
        self.assertEqual(main.title, "0.9.0-dev")
        self.assertEqual(main.ci, ("CI running", board.INFO))
        self.assertIn(("5 commits not in beta", board.INFO), main.badges)
        self.assertEqual(beta.title, "0.8.0-beta.4")
        self.assertEqual(beta.ci, ("CI passed", board.OK))
        self.assertIn(("2 commits not in main", board.WARN), beta.badges)
        self.assertFalse(stable.exists)
        self.assertEqual(apps.cells[1].title, "sdk 0.8.0")
        self.assertIn(("Catalog published", board.OK), apps.cells[1].badges)
        self.assertIn("apps/develop/0.8", apps.cells[0].detail)
        self.assertIn(("Catalog published", board.OK), apps.cells[0].badges)

    def test_stable_tag_and_protection(self):
        state = make_state(main="0.9.0", stable=True)
        state.tactility.versions["stable"] = "0.8.0"
        state.tactility.tags = {"v0.8.0"}
        state.tactility.protected = {"main": True, "beta": True, "stable": False}
        stable = board.rows(state)[0].cells[2]
        self.assertEqual(stable.title, "0.8.0")
        self.assertIn("tag v0.8.0", stable.detail)
        self.assertIn(("Not protected", board.WARN), stable.badges)

    def test_catalog_paths(self):
        state = make_state(apps_main="0.9.0", apps_beta="0.8.0", apps_stable=True)
        state.apps.versions["stable"] = "0.8.0"
        self.assertEqual(board.catalog_paths(state.apps), ["apps/develop/0.9/apps.json", "apps/beta/0.8/apps.json", "apps/stable/0.8/apps.json"])


if __name__ == "__main__":
    unittest.main()
