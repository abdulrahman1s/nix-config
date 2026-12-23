"""Checks for the nightly update: commit text and holding back broken parts."""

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
        inputs = nightly.input_changes(
            lock(agenix=(0, "a"), nixpkgs=(0, "a"), hjem=(0, "a")),
            lock(agenix=(86400, "b"), nixpkgs=(86400, "b"), hjem=(0, "a")),
        )
        apps = nightly.app_changes(
            {"codex": {"version": "1"}, "claude": {"version": "5", "hash": "a"}},
            {"codex": {"version": "2"}, "claude": {"version": "5", "hash": "b"}},
        )
        title, _, body = nightly.message(inputs, apps).partition("\n\n")
        self.assertEqual(
            title,
            "Update nixpkgs 1970-01-02, claude 5 (new file), codex 2 and 1 more",
        )
        self.assertIn("- codex: 1 → 2", body)
        self.assertIn("- agenix: 1970-01-01 → 1970-01-02", body)
        self.assertNotIn("hjem", body)

    def test_short_titles(self):
        one, two = ("a", "1", "2"), ("b", "1", "2")
        self.assertEqual(nightly.message([], [one]).split("\n")[0], "Update a 2")
        self.assertEqual(
            nightly.message([], [one, two]).split("\n")[0], "Update a 2 and b 2"
        )
        self.assertIn("indirect", nightly.message([], []))

    def test_two_versions_of_one_day_show_their_commits(self):
        changes = nightly.input_changes(
            lock(x=(5, "aaaaaaaaa")), lock(x=(9, "bbbbbbb"))
        )
        self.assertEqual(
            changes, [("x", "1970-01-01 (aaaaaaa)", "1970-01-01 (bbbbbbb)")]
        )


class HoldBackTests(unittest.TestCase):
    def run_update(self, broken=(), failing=()):
        """`broken` contents do not evaluate; `failing` commands do not work."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        files = {kind: Path(folder.name) / kind for kind in nightly.FILES}
        for path in files.values():
            path.write_text("old")

        def attempt(command, tries=1):
            kind = nightly.APPS if command[0] == "bash" else nightly.INPUTS
            files[kind].write_text(f"new {kind}")
            return kind not in failing

        def evaluates():
            texts = {path.read_text() for path in files.values()}
            return "error: broken" if texts & {f"new {kind}" for kind in broken} else ""

        with (
            patch.object(nightly, "FILES", files),
            patch.object(nightly, "attempt", attempt),
            patch.object(nightly, "evaluates", evaluates),
            patch.object(nightly, "log"),
            patch.object(nightly, "heading"),
        ):
            new, held = nightly.update()
        kept = {kind for kind, path in files.items() if path.read_text() != "old"}
        self.assertEqual(set(new), kept)
        return kept, set(held)

    def test_only_the_broken_part_is_held_back(self):
        apps, inputs = nightly.APPS, nightly.INPUTS
        self.assertEqual(self.run_update(), ({apps, inputs}, set()))
        self.assertEqual(self.run_update(broken=[inputs]), ({apps}, {inputs}))
        self.assertEqual(self.run_update(broken=[apps]), ({inputs}, {apps}))
        self.assertEqual(
            self.run_update(broken=[apps, inputs]), (set(), {apps, inputs})
        )

    def test_failed_lookup_leaves_the_other_part(self):
        apps, inputs = nightly.APPS, nightly.INPUTS
        self.assertEqual(self.run_update(failing=[apps]), ({inputs}, {apps}))
        self.assertEqual(
            self.run_update(failing=[apps], broken=[inputs]), (set(), {apps, inputs})
        )

    def test_nothing_new_is_no_failure(self):
        with tempfile.NamedTemporaryFile() as output:
            with (
                patch.dict(os.environ, {"GITHUB_OUTPUT": output.name}),
                patch.object(nightly, "update", return_value=({}, {})),
                patch.object(nightly, "log"),
                patch.object(nightly, "heading"),
                patch.object(nightly, "write_summary"),
            ):
                self.assertEqual(nightly.main(), 0)
            self.assertEqual(Path(output.name).read_text(), "held=\n")


if __name__ == "__main__":
    unittest.main()
