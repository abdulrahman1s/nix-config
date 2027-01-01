"""Checks for the readable build log."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import build_log
from build_log import BUILD, COPY, LOG_LINE, PHASE, PROGRESS, Build, History, Watcher

DRV = "/nix/store/0c1fz4mbz2nmgvbdr4a5a9n9v3yv7a1b-{}.drv"


class WatcherTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name)
        self.lines = []
        for name, value in (("LOGS", self.logs), ("log", self.lines.append)):
            patcher = patch.object(build_log, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.watcher, self.errors = Watcher(), []

    def event(self, action, number=1, **values):
        line = "@nix " + json.dumps({"action": action, "id": number, **values})
        self.watcher._line(7, line, self.errors)

    def build(self, name, *output, number=1, seconds=0):
        self.event("start", number, type=BUILD, fields=[DRV.format(name), "", 1, 1])
        self.watcher.builds[7, number].started -= seconds
        for text in output:
            self.event("result", number, type=LOG_LINE, fields=[text])

    def test_long_builds_are_named_and_quick_ones_counted(self):
        self.build("large-1.0", "compiling", seconds=125)
        self.event("stop")
        for number in (2, 3):
            self.build(f"etc-{number}", number=number)
            self.event("stop", number)
        self.watcher._end(7, 0, self.errors)
        text = "\n".join(self.lines)
        self.assertIn("large-1.0 built in 2 min 5 s", text)
        self.assertIn("2 quick builds", text)
        self.assertNotIn("etc-2", text)
        self.assertEqual(list(self.logs.iterdir()), [])
        self.assertEqual(self.watcher.history.of("large-1.1")["seconds"], 125)

    def test_failure_shows_its_own_log_and_the_telling_line(self):
        self.build("fine-1.0", "all good", number=2)
        self.event("stop", 2)
        self.build("bad-1.0", "building", "x.c:3: error: no such thing", "make: stop")
        self.event("stop")
        reason = f"error: Cannot build '{DRV.format('bad-1.0')}'. Reason: failed"
        self.event("msg", level=0, msg=reason)
        result = self.watcher._end(7, 1, self.errors)
        self.assertEqual(result.cause, "x.c:3: error: no such thing")
        self.assertTrue(any("bad-1.0: last 3 of 3" in line for line in self.lines))
        self.assertFalse(any("all good" in line for line in self.lines))
        self.assertEqual(len(list(self.logs.iterdir())), 1)

    def test_time_limit_shows_the_build_that_was_cut_off(self):
        self.build("slow-1.0", "still going", seconds=600)
        result = self.watcher._end(7, 124, self.errors)
        self.assertEqual(result.cause, "still going")
        self.assertTrue(any("stopped after 10 min" in line for line in self.lines))
        self.assertEqual(self.watcher.builds, {})
        self.assertEqual(self.watcher.history.known, {})

    def test_output_cannot_give_commands_to_github(self):
        self.build("bad-1.0", "::set-env name=x::y")
        self.watcher._end(7, 1, self.errors)
        self.assertFalse(any(line.startswith("::set-env") for line in self.lines))

    def test_report_tells_phase_and_expected_time(self):
        self.watcher.history = History(
            json.dumps({"linux": {"seconds": 6000, "lines": 1000, "seen": 1}})
        )
        self.build("linux-7.4.0", *["  CC x.o"] * 500, seconds=3000)
        self.event("result", type=PHASE, fields=["buildPhase"])
        line = self.watcher.report()[0]
        for part in ("linux-7.4.0", "50 min", "about 50% done", "buildPhase"):
            self.assertIn(part, line)

    def test_downloads_are_summed_by_cache(self):
        for number in (1, 2):
            fields = ["/nix/store/x", "https://cache.nixos.org", "local"]
            self.event("start", number, type=COPY, fields=fields)
            self.event("result", number, type=PROGRESS, fields=[1024, 1024, 0, 0])
        self.watcher._end(7, 0, self.errors)
        self.assertEqual(
            self.lines, ["↓ Downloaded 2 packages (2.0 KiB) from cache.nixos.org"]
        )


class HistoryTests(unittest.TestCase):
    def test_survives_versions_and_damage(self):
        history = History()
        history.add(Build("linux-7.4.0", 0, lines=5), 90)
        again = History(history.dump())
        self.assertEqual(again.of("linux-7.5.1")["seconds"], 90)
        for text in ("", "no", "[]", '{"a": 1}'):
            self.assertEqual(History(text).known, {})

    def test_forgets_what_was_not_built_for_long(self):
        old = {"seconds": 1, "lines": 1, "seen": int(time.time()) - 200 * 86400}
        self.assertEqual(History(json.dumps({"old": old})).dump(), "{}")


if __name__ == "__main__":
    unittest.main()
