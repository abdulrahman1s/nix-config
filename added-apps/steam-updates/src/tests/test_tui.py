import asyncio
from unittest import mock

from textual.widgets import DataTable

from steam_updates import steam, tui, updates
from tests.test_updates import SteamFixture, app_info, manifest


class TuiTests(SteamFixture):
    def test_deny_and_apply_while_steam_runs(self):
        self.write_appinfo({70: app_info("Half-Life", 200, {"1": "111"}),
                            220: app_info("Half-Life 2", 5, {"221": "222"})})
        path = self.write_manifest(self.root, manifest(70, "Half-Life", 100, {"1": "011"}))
        self.write_manifest(self.root, manifest(220, "Half-Life 2", 5, {"221": "222"}))
        running, calls = [True], []

        def shutdown():
            calls.append("shutdown")
            running[0] = False
            return True

        with mock.patch.object(steam, "steam_root", return_value=self.root), \
                mock.patch.object(steam, "steam_running", side_effect=lambda: running[0]), \
                mock.patch.object(steam, "shutdown_steam", side_effect=shutdown), \
                mock.patch.object(steam, "start_steam", side_effect=lambda: calls.append("start")):
            cells = asyncio.run(self.drive())

        self.assertEqual(calls, ["shutdown", "start"])
        self.assertEqual(cells, ["denied", "allowed"])
        self.assertEqual(steam.read_manifest(path)["AppState"]["buildid"], "200")
        self.assertEqual(list(updates.read_state()["denied"]), ["70"])

    async def drive(self):
        app = tui.SteamUpdates()
        async with app.run_test(size=(110, 30)) as pilot:
            await pilot.pause()
            table = app.query_one(DataTable)
            self.assertEqual(table.row_count, 2)
            await pilot.press("space")  # first row: Half-Life
            self.assertEqual(app.pending, {"70": True})
            await pilot.press("a")
            await pilot.pause()
            self.assertIsInstance(app.screen, tui.Confirm)
            await pilot.click("#yes")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertEqual(app.pending, {})
            return [str(table.get_row_at(i)[0]) for i in range(table.row_count)]
