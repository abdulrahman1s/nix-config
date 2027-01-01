"""Checks for the nightly update: commit text and holding back what is broken."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import nightly_update as nightly


def lock(**inputs):
    nodes = {"root": {"inputs": {name: name for name in inputs}}}
    for name, (time, rev) in inputs.items():
        nodes[name] = {"locked": {"lastModified": time, "rev": rev}}
    return {"nodes": nodes}


class MessageTests(unittest.TestCase):
    def test_title_starts_with_nixpkgs_and_lists_everything_below(self):
        names = ("agenix", "nixpkgs", "impermanence", "nixpak", "hjem")
        inputs = nightly.input_changes(
            lock(**dict.fromkeys(names, (0, "a"))),
            lock(**dict.fromkeys(names[:4], (86400, "b")), hjem=(0, "a")),
        )
        title, _, body = nightly.message(inputs).partition("\n\n")
        self.assertEqual(
            title, "Update nixpkgs 1970-01-02, agenix, impermanence and 1 more"
        )
        self.assertIn("- agenix: 1970-01-01 → 1970-01-02", body)
        self.assertNotIn("hjem", body)

    def test_short_titles(self):
        one, two = ("a", "1", "2"), ("b", "1", "2")
        self.assertEqual(nightly.message([one]).split("\n")[0], "Update a")
        self.assertEqual(nightly.message([one, two]).split("\n")[0], "Update a and b")
        self.assertIn("indirect", nightly.message([]))

    def test_two_versions_of_one_day_show_their_commits(self):
        changes = nightly.input_changes(
            lock(x=(5, "aaaaaaaaa")), lock(x=(9, "bbbbbbb"))
        )
        self.assertEqual(
            changes, [("x", "1970-01-01 (aaaaaaa)", "1970-01-01 (bbbbbbb)")]
        )


class HoldBackTests(unittest.TestCase):
    def run_update(self, written="new", works=True, reason=""):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "flake.lock"
            file.write_text("old")

            def attempt(_command, tries=1):
                file.write_text(written)
                return works

            with (
                patch.object(nightly, "LOCK", file),
                patch.object(nightly, "attempt", attempt),
                patch.object(nightly, "evaluates", return_value=reason),
                patch.object(nightly, "heading"),
            ):
                return (*nightly.update(), file.read_text())

    def test_what_does_not_work_is_held_back(self):
        self.assertEqual(self.run_update(), ("new", "", "new"))
        self.assertEqual(self.run_update(written="old"), ("", "", "old"))
        self.assertEqual(self.run_update(reason="broken"), ("", "broken", "old"))
        new, held, kept = self.run_update(works=False)
        self.assertEqual((new, kept), ("", "old"))
        self.assertIn("failed", held)

    def test_nothing_new_is_no_failure(self):
        with tempfile.NamedTemporaryFile() as output:
            with (
                patch.dict(os.environ, {"GITHUB_OUTPUT": output.name}),
                patch.object(nightly, "update", return_value=("", "")),
                patch.object(nightly, "log"),
                patch.object(nightly, "heading"),
                patch.object(nightly, "write_summary"),
            ):
                self.assertEqual(nightly.main(), 0)
            self.assertEqual(Path(output.name).read_text(), "held=\n")


if __name__ == "__main__":
    unittest.main()
