"""Regression checks for kernel scheduling and remembered build failures."""

import importlib.util
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from build_log import Result


def load(configuration=""):
    """The script as a run for this configuration sees it."""
    spec = importlib.util.spec_from_file_location(
        "nix_cache", Path(__file__).with_name("nix-cache.py")
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, {"NIX_CACHE_CONFIGURATION": configuration}):
        spec.loader.exec_module(module)
    return module


cache = load()

KERNEL = "/nix/store/kernel-linux.drv"
KERNEL_OUT = f"{KERNEL}^out"
MODULE = "/nix/store/module-wireview.drv^out"
OTHER = "/nix/store/other-package.drv^out"


class KernelBuildTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        for name in (
            "BUILT_PATHS",
            "EVALUATION_PATHS",
            "UPLOADED_PATHS",
            "NEXT_FAILURES",
        ):
            replacement = Path(temporary.name) / name
            patcher = patch.object(cache, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ("log", "error", "warning", "heading"):
            patcher = patch.object(cache, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.stats = cache.Stats()

    def test_kernel_finishes_before_parallel_packages(self):
        kernel_ready = threading.Event()
        workers = threading.Barrier(2)
        calls = []

        def build(target, kernel):
            calls.append(target)
            if target == KERNEL_OUT:
                kernel_ready.set()
            else:
                self.assertTrue(kernel_ready.is_set())
                workers.wait(timeout=5)
            return target, 0, 1.0, ""

        with patch.object(cache, "build_one", side_effect=build):
            cache.build_packages([MODULE, OTHER, KERNEL_OUT], KERNEL, self.stats)
        self.assertEqual(calls[0], KERNEL_OUT)
        self.assertCountEqual(calls, [KERNEL_OUT, MODULE, OTHER])
        self.assertEqual((self.stats.attempted, self.stats.succeeded), (3, 3))
        self.assertEqual(cache.read_lines(cache.NEXT_FAILURES), set())

    def test_kernel_failure_defers_packages_without_remembering_them(self):
        with patch.object(
            cache, "build_one", return_value=(KERNEL_OUT, 124, 1.0, "slow")
        ) as build:
            cache.build_packages([MODULE, KERNEL_OUT, OTHER], KERNEL, self.stats)
        build.assert_called_once_with(KERNEL_OUT, KERNEL)
        self.assertEqual((self.stats.attempted, self.stats.failed), (1, 1))
        self.assertEqual(cache.read_lines(cache.NEXT_FAILURES), {KERNEL_OUT})

    def test_skipped_kernel_cannot_be_restarted_by_package_workers(self):
        cache.write_lines(cache.NEXT_FAILURES, {KERNEL_OUT, OTHER})
        with patch.object(cache, "build_one") as build:
            cache.build_packages([MODULE], KERNEL, self.stats)
        build.assert_not_called()
        self.assertEqual((self.stats.attempted, self.stats.failed), (0, 2))
        self.assertEqual(cache.read_lines(cache.NEXT_FAILURES), {KERNEL_OUT, OTHER})

    def test_cached_kernel_allows_modules_and_preserves_other_failures(self):
        cache.write_lines(cache.NEXT_FAILURES, {OTHER})
        with patch.object(
            cache, "build_one", return_value=(MODULE, 0, 1.0, "")
        ) as build:
            cache.build_packages([MODULE], KERNEL, self.stats)
        build.assert_called_once_with(MODULE, KERNEL)
        self.assertEqual((self.stats.succeeded, self.stats.failed), (1, 1))
        self.assertEqual(cache.read_lines(cache.NEXT_FAILURES), {OTHER})

    def test_multiple_kernel_outputs_are_built_together_once(self):
        with patch.object(
            cache, "build_one", return_value=(KERNEL_OUT, 0, 1.0, "")
        ) as build:
            cache.build_packages([KERNEL_OUT, f"{KERNEL}^dev"], KERNEL, self.stats)
        build.assert_called_once_with(KERNEL_OUT, KERNEL)
        self.assertEqual((self.stats.attempted, self.stats.succeeded), (2, 2))

    def test_module_failure_is_remembered(self):
        with patch.object(cache, "build_one", return_value=(MODULE, 1, 1.0, "bad")):
            cache.build_packages([MODULE], KERNEL, self.stats)
        self.assertEqual(cache.read_lines(cache.NEXT_FAILURES), {MODULE})
        self.assertEqual((self.stats.attempted, self.stats.failed), (1, 1))

    def test_no_targets_keeps_failure_count(self):
        cache.write_lines(cache.NEXT_FAILURES, {KERNEL_OUT})
        with patch.object(cache, "build_one") as build:
            cache.build_packages([], KERNEL, self.stats)
        build.assert_not_called()
        self.assertEqual((self.stats.attempted, self.stats.failed), (0, 1))

    def test_kernel_command_builds_all_outputs_with_full_cpu_budget(self):
        with patch.object(
            cache.WATCHER, "run", return_value=Result(0, [], "last line")
        ) as run:
            self.assertEqual(cache.build_one(KERNEL_OUT, KERNEL)[:2], (KERNEL_OUT, 0))
        command = run.call_args.args[0]
        self.assertEqual(command[-1], f"{KERNEL}^*")
        self.assertEqual(command[command.index("--kill-after=2m") + 1], "270m")
        self.assertEqual(command[command.index("cores") + 1], "0")
        self.assertEqual(command[command.index("max-jobs") + 1], "1")

    def test_module_command_keeps_its_shorter_limit(self):
        with patch.object(
            cache.WATCHER, "run", return_value=Result(124, [], "last line")
        ) as run:
            target, status, _, reason = cache.build_one(MODULE, KERNEL)
        self.assertEqual((target, status), (MODULE, 124))
        self.assertIn("time limit of 45 min", reason)
        self.assertIn("last line", reason)
        command = run.call_args.args[0]
        self.assertEqual(command[-1], MODULE)
        self.assertEqual(command[command.index("--kill-after=2m") + 1], "45m")
        self.assertEqual(command[command.index("cores") + 1], "2")

    def test_retry_input_requeues_remembered_failures(self):
        evaluation = {
            "system": "/nix/store/system.drv",
            "kernel": KERNEL,
            "packages": [
                {"target": target, "path": target.split(".", 1)[0]}
                for target in (KERNEL_OUT, MODULE)
            ],
        }
        client = SimpleNamespace(
            read=lambda key: (200, f"{KERNEL_OUT}\n{MODULE}\n".encode())
        )
        plan = "\n".join(f"  {target.split('^')[0]}" for target in (KERNEL_OUT, MODULE))
        for retry in ("false", "true"):
            with (
                self.subTest(retry=retry),
                patch.dict(cache.os.environ, {"RETRY_FAILED": retry}),
                patch.object(cache, "snapshot_built_records", return_value=[]),
                patch.object(
                    cache.subprocess,
                    "run",
                    side_effect=[
                        subprocess.CompletedProcess([], 0, json.dumps(evaluation)),
                        subprocess.CompletedProcess([], 0, plan),
                    ],
                ),
            ):
                targets, *_ = cache.evaluate_targets(client, self.stats)
            expected = {KERNEL_OUT, MODULE} if retry == "true" else set()
            self.assertEqual(set(targets), expected)
            self.assertEqual(
                cache.read_lines(cache.NEXT_FAILURES), {KERNEL_OUT, MODULE} - expected
            )


OURS, THEIRS, STALE = "a" * 32, "b" * 32, "c" * 32
SYSTEM_DRV = "/nix/store/system.drv"


class FakeBucket:
    def __init__(self, **state):
        """State keys are named like their arguments, e.g. live_hashes."""
        self.objects = {
            f"ci/{name.replace('_', '-')}": value for name, value in state.items()
        }
        for digest in (OURS, THEIRS, STALE):
            self.objects[f"{digest}.narinfo"] = f"URL: nar/{digest[0]}.nar.zst\n"
            self.objects[f"nar/{digest[0]}.nar.zst"] = "content"

    def read(self, key):
        value = self.objects.get(key)
        if isinstance(value, int):
            return value, b""
        return (404, b"") if value is None else (200, value.encode())

    def upload_metadata(self, key, contents):
        self.objects[key] = contents

    def admin(self, method, endpoint, data=None):
        if method == "GET":
            return {
                "objects": [{"key": key, "size": 1} for key in self.objects],
                "cursor": None,
            }
        for key in data["keys"]:
            del self.objects[key]
        return {"deleted": len(data["keys"])}

    def kept(self):
        return {digest for digest in (OURS, THEIRS, STALE) if self.has(digest)}

    def has(self, digest):
        found = f"{digest}.narinfo" in self.objects
        assert found == (f"nar/{digest[0]}.nar.zst" in self.objects)
        return found


class SharedBucketTests(unittest.TestCase):
    def prune(self, bucket, module=cache, live=OURS):
        stats = module.Stats()
        stats.generation = "current"
        with (
            patch.object(module, "log"),
            patch.object(module, "warning") as warning,
        ):
            module.prune_obsolete_cache(bucket, stats, SYSTEM_DRV, set(), {live})
        return warning

    def test_pruning_keeps_what_any_configuration_needs(self):
        bucket = FakeBucket(macbook_live_hashes=f"{THEIRS}\n")
        self.prune(bucket).assert_not_called()
        self.assertEqual(bucket.kept(), {OURS, THEIRS})
        self.assertEqual(bucket.objects["ci/live-hashes"], f"{OURS}\n")
        self.assertEqual(bucket.objects["ci/pruned-system-drv"], f"{SYSTEM_DRV}\n")
        self.assertEqual(bucket.objects["ci/macbook-live-hashes"], f"{THEIRS}\n")

    def test_configuration_that_never_ran_does_not_block(self):
        bucket = FakeBucket()
        self.prune(bucket).assert_not_called()
        self.assertEqual(bucket.kept(), {OURS})

    def test_missing_or_unreadable_list_blocks_pruning(self):
        cases = [
            {f"macbook_{name.replace('-', '_')}": "x"} for name in cache.STATE_NAMES
        ]
        cases += [{"macbook_live_hashes": value} for value in ("", "<html>", 500)]
        for state in cases:
            with self.subTest(state=state):
                bucket = FakeBucket(**state)
                self.prune(bucket).assert_called_once()
                self.assertEqual(bucket.kept(), {OURS, THEIRS, STALE})
                self.assertNotIn("ci/pruned-system-drv", bucket.objects)

    def test_the_other_side_protects_the_pc_system_too(self):
        bucket = FakeBucket(flake_lock_hash="digest")
        self.prune(bucket, load("macbook"), THEIRS).assert_called_once()
        self.assertEqual(bucket.kept(), {OURS, THEIRS, STALE})
        bucket.objects["ci/live-hashes"] = f"{OURS}\n"
        self.prune(bucket, load("macbook"), THEIRS).assert_not_called()
        self.assertEqual(bucket.kept(), {OURS, THEIRS})
        self.assertEqual(bucket.objects["ci/macbook-live-hashes"], f"{THEIRS}\n")

    def test_announcing_keeps_the_old_list_until_success(self):
        bucket = FakeBucket(live_hashes=f"{STALE}\n")
        cache.announce_live_hashes(bucket, {OURS})
        self.assertEqual(bucket.objects["ci/live-hashes"], f"{OURS}\n{STALE}\n")

    def test_unchanged_system_is_left_alone(self):
        bucket = FakeBucket(
            live_hashes=f"{OURS}\n", pruned_system_drv=f"{SYSTEM_DRV}\n"
        )
        self.prune(bucket)
        self.assertEqual(bucket.kept(), {OURS, THEIRS, STALE})

    def test_leftovers_of_a_failed_run_are_removed_from_an_unchanged_system(self):
        bucket = FakeBucket(
            live_hashes=f"{OURS}\n{STALE}\n", pruned_system_drv=f"{SYSTEM_DRV}\n"
        )
        self.prune(bucket)
        self.assertEqual(bucket.kept(), {OURS})
        self.assertEqual(bucket.objects["ci/live-hashes"], f"{OURS}\n")


class ConfigurationTests(unittest.TestCase):
    names = (
        "LOCK_DIGEST_KEY",
        "EVALUATION_MANIFEST_KEY",
        "PRUNED_SYSTEM_KEY",
        "HISTORY_KEY",
        "FAILURES_KEY",
        "LIVE_KEY",
    )
    suffixes = (
        "flake-lock-hash",
        "evaluation-paths",
        "pruned-system-drv",
        "build-history",
        "failed-targets",
        "live-hashes",
    )

    def test_each_configuration_has_its_own_keys(self):
        for configuration, prefix in (("", "ci/"), ("macbook", "ci/macbook-")):
            with self.subTest(configuration=configuration):
                module = load(configuration)
                keys = [getattr(module, name) for name in self.names]
                self.assertEqual(keys, [prefix + suffix for suffix in self.suffixes])
                self.assertEqual(
                    module.SYSTEM, f".#nixosConfigurations.{configuration or 'ci'}"
                )
                # What the Worker accepts.
                for key in keys:
                    self.assertRegex(key, r"^ci/[a-z0-9-]+$")

    def test_an_unlisted_configuration_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "Unknown"):
            load("typo").run_pipeline()


class PublishTests(unittest.TestCase):
    def test_archives_are_uploaded_before_the_narinfos_that_promise_them(self):
        sent = []
        client = SimpleNamespace(upload=lambda key, path: sent.append(key))
        paths = [f"/nix/store/{number}-package" for number in range(9)]

        def export(_paths, folder, _key):
            folder.joinpath("nar").mkdir()
            folder.joinpath("nix-cache-info").write_text("")
            for number in range(9):
                folder.joinpath("nar", f"{number}.nar.zst").write_text("content")
                folder.joinpath(f"{number}.narinfo").write_text("")

        stats = cache.Stats()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(cache, "UPLOADED_PATHS", Path(folder) / "uploaded"),
            patch.object(cache, "selected_built_paths", return_value=paths),
            patch.object(cache, "export_paths", export),
            patch.object(cache, "log"),
            patch.dict(cache.os.environ, {"NIX_CACHE_SIGNING_KEY": "name:key"}),
        ):
            cache.publish(client, stats, threading.Lock(), include_failure_state=False)
            uploaded = cache.read_lines(cache.UPLOADED_PATHS)
        kinds = [key.endswith(".narinfo") for key in sent]
        self.assertEqual(kinds, sorted(kinds))
        self.assertEqual((len(sent), sum(kinds)), (19, 9))
        self.assertEqual((stats.uploaded, stats.uploaded_bytes), (9, 63))
        self.assertEqual(uploaded, set(paths))


class SummaryTests(unittest.TestCase):
    def test_summary_names_what_failed_and_why(self):
        stats = cache.Stats()
        stats.packages = [
            ("fine-1.0", "built", 70, ""),
            ("broken-2.0", "failed", 5, "error: no such header"),
        ]
        stats.error = "Did not build: broken-2.0"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "summary"
            with (
                patch.dict(cache.os.environ, {"GITHUB_STEP_SUMMARY": str(path)}),
                patch.object(cache, "log"),
            ):
                stats.write_summary()
            text = path.read_text()
        self.assertTrue(text.startswith("### ❌ Did not build: broken-2.0"))
        self.assertIn("error: no such header", text)
        self.assertLess(text.index("| broken-2.0"), text.index("| fine-1.0"))
        self.assertIn("1 min 10 s", text)


class PostBuildHookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.records = Path(temporary.name) / "built-paths"
        patcher = patch.object(cache, "BUILT_PATHS", self.records)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(
            cache.os.environ,
            {
                "DRV_PATH": "/nix/store/a.drv",
                "OUT_PATHS": "/nix/store/a /nix/store/a-dev",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_hook_appends_to_the_pipeline_file(self):
        self.records.write_text("/nix/store/z.drv\t/nix/store/z\n")
        cache.record_built_paths()
        self.assertEqual(
            self.records.read_text().splitlines(),
            [
                "/nix/store/z.drv\t/nix/store/z",
                "/nix/store/a.drv\t/nix/store/a",
                "/nix/store/a.drv\t/nix/store/a-dev",
            ],
        )

    def test_hook_never_creates_the_file(self):
        # A root-owned file would block the runner's later truncation.
        cache.record_built_paths()
        self.assertFalse(self.records.exists())


if __name__ == "__main__":
    unittest.main()
