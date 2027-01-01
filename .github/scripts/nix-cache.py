#!/usr/bin/env -S python3 -B
"""Build, export, upload, and prune the private Nix binary cache."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlencode

from build_log import (
    History,
    Watcher,
    duration,
    error,
    escape,
    heading,
    listed,
    log,
    store_name,
    warning,
)
from build_log import size as readable_size

BUILT_PATHS = Path("/tmp/nix-cache-built-paths")
EVALUATION_PATHS = Path("/tmp/nix-cache-evaluation-paths")
UPLOADED_PATHS = Path("/tmp/nix-cache-uploaded-paths")
NEXT_FAILURES = Path("/tmp/nix-cache-failed-targets-next")
# Every configuration that fills the bucket. Pruning keeps what any of them needs.
CONFIGURATIONS = ("ci", "macbook")
CONFIGURATION = os.environ.get("NIX_CACHE_CONFIGURATION") or "ci"
# What a configuration has written once it has run.
STATE_NAMES = (
    "flake-lock-hash",
    "evaluation-paths",
    "pruned-system-drv",
    "build-history",
    "failed-targets",
)


def state_key(configuration: str, name: str) -> str:
    # `ci` keeps the plain names; the update program on the PC reads one. The
    # Worker allows no further slash after `ci/`.
    prefix = "" if configuration == "ci" else f"{configuration}-"
    return f"ci/{prefix}{name}"


LOCK_DIGEST_KEY = state_key(CONFIGURATION, "flake-lock-hash")
EVALUATION_MANIFEST_KEY = state_key(CONFIGURATION, "evaluation-paths")
PRUNED_SYSTEM_KEY = state_key(CONFIGURATION, "pruned-system-drv")
HISTORY_KEY = state_key(CONFIGURATION, "build-history")  # how long builds took before
FAILURES_KEY = state_key(CONFIGURATION, "failed-targets")
LIVE_KEY = state_key(CONFIGURATION, "live-hashes")  # store hashes it still needs
UPLOADS = 6  # at the same time
TIMED_OUT = (124, 137)  # what `timeout` returns
PART_SIZE = 8 * 1024 * 1024
SINGLE_UPLOAD_LIMIT = 50 * 1024 * 1024
STORE_HASH = re.compile(r"^[0-9a-df-np-sv-z]{32}$")
# flake.nix's CI variant leaves out packages that need licensed downloads.
SYSTEM = f".#nixosConfigurations.{CONFIGURATION}"
NAR_KEY = re.compile(r"^nar/[0-9a-z]+\.nar\.zst$")


WATCHER = Watcher()


@contextmanager
def group(title: str):
    started = time.monotonic()
    log(f"::group::{escape(title)}")
    try:
        yield
    finally:
        log("::endgroup::")
        log(f"  took {duration(time.monotonic() - started)}")


def run(
    command: list[str], *, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        check=False,
        input=input_text,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or "(no command output)"
        raise RuntimeError(f"{shlex.join(command)} failed:\n{detail}")
    return result


def read_lines(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {line for line in path.read_text().splitlines() if line}


def write_lines(path: Path, lines: set[str] | list[str]) -> None:
    ordered = sorted(set(lines))
    path.write_text("".join(f"{line}\n" for line in ordered))


def record_built_paths() -> None:
    drv_path = os.environ.get("DRV_PATH")
    out_paths = os.environ.get("OUT_PATHS", "").split()
    if not drv_path or not out_paths:
        raise RuntimeError("post-build hook requires DRV_PATH and OUT_PATHS")
    # The daemon runs this hook as root, and fs.protected_regular denies root
    # an O_CREAT open of the runner's file in sticky /tmp. The pipeline creates
    # the file first; without it there is no pipeline to record builds for.
    try:
        fd = os.open(BUILT_PATHS, os.O_WRONLY | os.O_APPEND)
    except FileNotFoundError:
        return
    with os.fdopen(fd, "a") as records:
        fcntl.flock(records, fcntl.LOCK_EX)
        for path in out_paths:
            records.write(f"{drv_path}\t{path}\n")


class CacheClient:
    def __init__(self) -> None:
        self.base_url = os.environ.get("NIX_CACHE_URL", "").rstrip("/")
        token = os.environ.get("NIX_CACHE_WRITE_TOKEN", "")
        if not self.base_url.startswith("https://") or not token:
            raise RuntimeError("NIX_CACHE_URL and NIX_CACHE_WRITE_TOKEN are required")
        auth_fd, auth_name = tempfile.mkstemp(prefix="nix-cache-curl-")
        os.close(auth_fd)
        self.auth_config = Path(auth_name)
        self.auth_config.write_text(f'header = "Authorization: Bearer {token}"\n')
        self.auth_config.chmod(0o600)

    def close(self) -> None:
        self.auth_config.unlink(missing_ok=True)

    def read(self, key: str) -> tuple[int, bytes]:
        with tempfile.NamedTemporaryFile(prefix="nix-cache-response-") as response:
            result = subprocess.run(
                [
                    "curl",
                    "--netrc-file",
                    str(Path.home() / ".netrc"),
                    "--silent",
                    "--show-error",
                    "--retry",
                    "3",
                    "--retry-all-errors",
                    "--connect-timeout",
                    "10",
                    "--max-time",
                    "180",
                    "--output",
                    response.name,
                    "--write-out",
                    "%{http_code}",
                    f"{self.base_url}/{quote(key, safe='/')}",
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if result.returncode:
                raise RuntimeError(f"cache request failed: {result.stderr.strip()}")
            return int(result.stdout), Path(response.name).read_bytes()

    def send(
        self,
        method: str,
        key: str,
        *,
        data: bytes | None = None,
        path: Path | None = None,
        **query: str | int,
    ) -> bytes:
        url = f"{self.base_url}/upload/{quote(key, safe='/')}"
        if query:
            url += "?" + urlencode(query)
        payload = None
        if data is not None:
            payload_fd, payload_name = tempfile.mkstemp(prefix="nix-cache-payload-")
            os.close(payload_fd)
            payload = Path(payload_name)
            payload.write_bytes(data)
            path = payload
        command = [
            "curl",
            "--config",
            str(self.auth_config),
            "--silent",
            "--show-error",
            "--fail-with-body",
            "--retry",
            "3",
            "--retry-all-errors",
            "--connect-timeout",
            "10",
            "--max-time",
            "180",
            "--request",
            method,
            "--url",
            url,
        ]
        if path is not None:
            command.extend(("--data-binary", f"@{path}"))
        try:
            result = subprocess.run(command, check=False, capture_output=True)
        finally:
            if payload is not None:
                payload.unlink(missing_ok=True)
        if result.returncode:
            detail = result.stderr.decode(errors="replace").strip()
            raise RuntimeError(f"upload of {key} failed: {detail}")
        return result.stdout

    def upload(self, key: str, path: Path) -> None:
        if path.stat().st_size <= SINGLE_UPLOAD_LIMIT:
            self.send("PUT", key, path=path)
            return

        upload_id = json.loads(self.send("POST", key, multipart="start"))["uploadId"]
        parts = []
        try:
            with path.open("rb") as source:
                part_number = 1
                while chunk := source.read(PART_SIZE):
                    part = json.loads(
                        self.send(
                            "PUT",
                            key,
                            data=chunk,
                            multipart="part",
                            uploadId=upload_id,
                            partNumber=part_number,
                        )
                    )
                    parts.append(part)
                    part_number += 1
            self.send(
                "POST",
                key,
                data=json.dumps({"parts": parts}).encode(),
                multipart="complete",
                uploadId=upload_id,
            )
        except Exception:
            try:
                self.send("DELETE", key, multipart="abort", uploadId=upload_id)
            except RuntimeError as exception:
                warning(f"Could not abort multipart upload for {key}: {exception}")
            raise

    def upload_metadata(self, key: str, contents: str) -> None:
        self.send("PUT", key, data=contents.encode())

    def admin(
        self, method: str, endpoint: str, *, data: dict | None = None, **query: str
    ) -> dict:
        with tempfile.NamedTemporaryFile(prefix="nix-cache-admin-") as response:
            payload = None
            if data is not None:
                payload_fd, payload_name = tempfile.mkstemp(
                    prefix="nix-cache-admin-body-"
                )
                os.close(payload_fd)
                payload = Path(payload_name)
                payload.write_text(json.dumps(data))
            url = f"{self.base_url}/admin/{endpoint}"
            if query:
                url += "?" + urlencode(query)
            command = [
                "curl",
                "--config",
                str(self.auth_config),
                "--silent",
                "--show-error",
                "--retry",
                "3",
                "--retry-all-errors",
                "--connect-timeout",
                "10",
                "--max-time",
                "180",
                "--request",
                method,
                "--output",
                response.name,
                "--write-out",
                "%{http_code}",
                "--url",
                url,
            ]
            if payload is not None:
                command.extend(("--header", "Content-Type: application/json"))
                command.extend(("--data-binary", f"@{payload}"))
            try:
                result = subprocess.run(
                    command, check=False, capture_output=True, text=True
                )
            finally:
                if payload is not None:
                    payload.unlink(missing_ok=True)
            if result.returncode:
                raise RuntimeError(
                    f"cache admin request failed: {result.stderr.strip()}"
                )
            status = int(result.stdout)
            if status != 200:
                detail = Path(response.name).read_text(errors="replace").strip()
                if status == 404:
                    raise RuntimeError(
                        "The deployed cache Worker lacks pruning endpoints; deploy "
                        "cloudflare/nix-cache/worker.js before refreshing the cache"
                    )
                raise RuntimeError(
                    f"cache admin request returned HTTP {status}: {detail}"
                )
            return json.loads(Path(response.name).read_text())


class Stats:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.generation = "not checked"
        self.pruned = 0
        self.pruned_bytes = 0
        self.attempted = 0
        self.succeeded = 0
        self.failed = 0
        self.uploaded = 0
        self.uploaded_bytes = 0
        self.system = "not reached"
        # [(name, "built" / "failed" / "skipped", seconds, cause)]
        self.packages: list[tuple[str, str, float, str]] = []
        self.error = ""

    def headline(self) -> str:
        if self.error:
            return f"❌ {self.error}"
        built = [name for name, state, *_ in self.packages if state == "built"]
        if built:
            return f"✅ Built {listed(built, 3)}. The system is ready to download."
        return "✅ No package had to be built. The system is ready to download."

    def write_summary(self) -> None:
        took = duration(time.monotonic() - self.started)
        log(f"\n{self.headline()} ({took})")
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if not summary_path:
            return
        lines = [
            f"### {self.headline()}",
            "",
            f"Configuration: {CONFIGURATION}",
            "",
            f"Commit: {commit_title()}",
            "",
        ]
        if self.packages:
            words = {
                "failed": "❌ failed",
                "skipped": "⏭️ skipped, it failed before",
                "built": "✅ built",
            }
            order = list(words)
            lines += ["| Package | Result | Time |", "| --- | --- | ---: |"]
            for name, state, seconds, _ in sorted(
                self.packages, key=lambda entry: (order.index(entry[1]), -entry[2])
            ):
                time_taken = duration(seconds) if seconds else ""
                lines.append(f"| {name} | {words[state]} | {time_taken} |")
            lines.append("")
        for name, state, _, reason in self.packages:
            if state == "failed" and reason:
                shown = reason.replace("```", "` ` `")
                lines += [f"**Why {name} failed**", "", "```text", shown, "```", ""]
        if WATCHER.finished:
            slowest = sorted(WATCHER.finished, key=lambda entry: -entry[1])[:15]
            lines += [
                "<details><summary>Slowest builds</summary>",
                "",
                "| Build | Time |",
                "| --- | ---: |",
                *(f"| {name} | {duration(seconds)} |" for name, seconds in slowest),
                "",
                "</details>",
                "",
            ]
        removed = f"{self.pruned:,} files, {readable_size(self.pruned_bytes)}"
        uploaded = f"{self.uploaded:,} packages, {readable_size(self.uploaded_bytes)}"
        lines += [
            "| | |",
            "| --- | --- |",
            f"| Whole system | {self.system} |",
            f"| Added to the cache | {uploaded} |",
            f"| Removed from the cache | {removed} |",
            f"| Total time | {took} |",
            "",
        ]
        with Path(summary_path).open("a") as summary:
            summary.write("\n".join(lines))


def commit_title() -> str:
    result = subprocess.run(
        ["git", "log", "-1", "--format=%h %s"],
        check=False,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() or "unknown"


def configure_nix() -> None:
    # Keep CI on the system's cache policy; keys in flake nixConfig would also
    # be forwarded by local clients that cannot change the daemon's trust.
    config = json.loads(
        run(
            [
                "nix",
                "eval",
                "--json",
                "--no-update-lock-file",
                f"{SYSTEM}.config.nix.settings",
                "--apply",
                # A hardware module may add its cache as an `extra-` setting.
                "settings: { "
                "substituters = settings.substituters "
                "++ settings.extra-substituters or [ ]; "
                "trusted-public-keys = settings.trusted-public-keys "
                "++ settings.extra-trusted-public-keys or [ ]; }",
            ]
        ).stdout
    )
    extra = "\n".join(
        (
            "extra-substituters = " + " ".join(config["substituters"]),
            "extra-trusted-public-keys = " + " ".join(config["trusted-public-keys"]),
        )
    )
    os.environ["NIX_CONFIG"] = f"{os.environ.get('NIX_CONFIG', '')}\n{extra}"


def check_generation(client: CacheClient, stats: Stats) -> str:
    status, _ = client.read("nix-cache-info")
    if status not in (200, 404):
        raise RuntimeError(f"private cache availability check returned HTTP {status}")
    client.admin("GET", "cache-objects")

    digest = hashlib.sha256(Path("flake.lock").read_bytes()).hexdigest()
    status, body = client.read(LOCK_DIGEST_KEY)
    if status == 200 and body.decode().strip() == digest:
        stats.generation = "current"
        log("The cache was last filled from this same flake.lock.")
        return digest
    if status not in (200, 404):
        raise RuntimeError(f"cache generation check returned HTTP {status}")
    previous = body.decode().strip()[:12] if status == 200 else "untracked"
    stats.generation = "pending pruning"
    log(
        "flake.lock changed since the cache was last filled "
        f"({previous} → {digest[:12]})."
    )
    return digest


def snapshot_built_records() -> list[tuple[str, str]]:
    if not BUILT_PATHS.exists():
        return []
    with BUILT_PATHS.open() as records:
        fcntl.flock(records, fcntl.LOCK_SH)
        return [
            tuple(line.split("\t", 1))
            for line in records.read().splitlines()
            if "\t" in line
        ]


def selected_built_paths() -> list[str]:
    # Fixed-output downloads are build inputs too. If omitted, a fresh runner
    # fetches them again, even when all downstream outputs were cached.
    paths = {path for _, path in snapshot_built_records()}
    return sorted(paths - read_lines(UPLOADED_PATHS))


def export_paths(paths: list[str], cache: Path, signing_key: Path) -> None:
    cache.joinpath("nar").mkdir(parents=True)
    cache.joinpath("nix-cache-info").write_text(
        "StoreDir: /nix/store\nWantMassQuery: 1\nPriority: 40\n"
    )
    key_name = signing_key.read_text().split(":", 1)[0]
    run(
        ["nix", "store", "sign", "--key-file", str(signing_key), "--stdin"],
        input_text="".join(f"{path}\n" for path in paths),
    )
    info = json.loads(
        run(["nix", "path-info", "--json", "--json-format", "1", *paths]).stdout
    )

    for path in paths:
        path_info = info[path]
        temporary_nar = cache / "nar" / f"{Path(path).name}.nar.zst"
        dump = subprocess.Popen(
            ["nix", "store", "dump-path", path], stdout=subprocess.PIPE
        )
        compression = subprocess.Popen(
            ["zstd", "--quiet", "-T1", "-3", "-o", str(temporary_nar)],
            stdin=dump.stdout,
        )
        if dump.stdout is not None:
            dump.stdout.close()
        compression_status = compression.wait()
        dump_status = dump.wait()
        if dump_status or compression_status:
            raise RuntimeError(f"failed to export {path}")

        file_hash = run(
            [
                "nix",
                "hash",
                "file",
                "--type",
                "sha256",
                "--base32",
                str(temporary_nar),
            ]
        ).stdout.strip()
        nar_name = f"{file_hash}.nar.zst"
        temporary_nar.rename(cache / "nar" / nar_name)
        signature = next(
            signature
            for signature in path_info["signatures"]
            if signature.startswith(f"{key_name}:")
        )
        references = " ".join(
            Path(reference).name for reference in path_info["references"]
        )
        narinfo = [
            f"StorePath: {path}",
            f"URL: nar/{nar_name}",
            "Compression: zstd",
            f"FileHash: sha256:{file_hash}",
            f"FileSize: {(cache / 'nar' / nar_name).stat().st_size}",
            f"NarHash: {path_info['narHash']}",
            f"NarSize: {path_info['narSize']}",
            f"References: {references}",
            f"Sig: {signature}",
        ]
        if path_info.get("ca"):
            narinfo.append(f"CA: {path_info['ca']}")
        store_hash = Path(path).name.split("-", 1)[0]
        cache.joinpath(f"{store_hash}.narinfo").write_text("\n".join(narinfo) + "\n")


def publish(
    client: CacheClient,
    stats: Stats,
    publish_lock: threading.Lock,
    *,
    include_failure_state: bool,
) -> int:
    with publish_lock:
        paths = selected_built_paths()
        if paths:
            started = time.monotonic()
            with (
                tempfile.TemporaryDirectory(prefix="nix-binary-cache-") as cache_dir,
                tempfile.NamedTemporaryFile(
                    mode="w", prefix="nix-cache-signing-key-"
                ) as signing_key,
            ):
                os.chmod(signing_key.name, 0o600)
                signing_key.write(os.environ["NIX_CACHE_SIGNING_KEY"] + "\n")
                signing_key.flush()
                cache = Path(cache_dir)
                export_paths(paths, cache, Path(signing_key.name))
                nars = sorted((cache / "nar").glob("*.nar.zst"))
                narinfos = sorted(cache.glob("*.narinfo"))
                total = sum(path.stat().st_size for path in nars)
                client.upload("nix-cache-info", cache / "nix-cache-info")
                # Every archive goes before any narinfo, because a narinfo
                # promises that its archive is there.
                with ThreadPoolExecutor(max_workers=UPLOADS) as executor:
                    list(
                        executor.map(
                            lambda path: client.upload(f"nar/{path.name}", path), nars
                        )
                    )
                    list(
                        executor.map(
                            lambda path: client.upload(path.name, path), narinfos
                        )
                    )
            write_lines(UPLOADED_PATHS, read_lines(UPLOADED_PATHS) | set(paths))
            stats.uploaded += len(paths)
            stats.uploaded_bytes += total
            took = duration(time.monotonic() - started)
            log(
                f"↑ Added {len(paths)} package{'s' if len(paths) != 1 else ''} to the "
                f"cache ({readable_size(total)}, {took}): "
                f"{listed(sorted({store_name(path) for path in paths}))}"
            )
        if include_failure_state:
            client.upload(FAILURES_KEY, NEXT_FAILURES)
        return len(paths)


class IncrementalUploader:
    def __init__(
        self, client: CacheClient, stats: Stats, publish_lock: threading.Lock
    ) -> None:
        self.client = client
        self.stats = stats
        self.publish_lock = publish_lock
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._loop, name="cache-uploader", daemon=True
        )

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join()

    def _loop(self) -> None:
        while not self.stop_event.wait(60):
            try:
                publish(
                    self.client,
                    self.stats,
                    self.publish_lock,
                    include_failure_state=False,
                )
            except Exception as exception:  # noqa: BLE001 - retry any periodic failure.
                warning(f"Incremental cache upload failed; retrying later: {exception}")


def evaluate_targets(
    client: CacheClient, stats: Stats
) -> tuple[list[str], str, set[str], str, bool]:
    with group("Read the configuration and see what is missing"):
        BUILT_PATHS.write_text("")
        EVALUATION_PATHS.write_text("")
        UPLOADED_PATHS.write_text("")
        NEXT_FAILURES.write_text("")

        # Each separate `nix eval` re-evaluates the whole NixOS module system.
        expression = (
            "n: { system = n.config.system.build.toplevel.drvPath; "
            "kernel = n.config.boot.kernelPackages.kernel.drvPath; "
            'packages = builtins.map (p: { target = "${p.drvPath}^${p.outputName}"; path = p.outPath; }) '
            "(n.config.environment.systemPackages ++ "
            "builtins.concatMap (u: u.packages) (builtins.attrValues n.config.users.users) ++ "
            "n.config.services.udev.packages ++ n.config.boot.extraModulePackages ++ "
            "[ n.config.boot.kernelPackages.kernel ]); }"
        )
        evaluated = subprocess.run(
            [
                "nix",
                "eval",
                "--json",
                SYSTEM,
                "--apply",
                expression,
                "--no-update-lock-file",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        messages = evaluated.stderr or ""
        if evaluated.returncode:
            raise RuntimeError(f"The configuration has an error:\n{messages[-3000:]}")
        # Nix repeats a warning for every place that causes it.
        for text in dict.fromkeys(re.findall(r"evaluation warning:\S* (.*)", messages)):
            log(f"Warning from the configuration: {text}")
        evaluation = json.loads(evaluated.stdout)
        write_lines(EVALUATION_PATHS, {path for _, path in snapshot_built_records()})
        packages = evaluation["packages"]
        candidates = sorted({package["target"] for package in packages})
        package_paths = {package["path"] for package in packages}
        kernel_drv = evaluation["kernel"]
        system_drv = evaluation["system"]

        plan = subprocess.run(
            [
                "nix",
                "build",
                "--dry-run",
                "--no-link",
                "--no-update-lock-file",
                *candidates,
                f"{system_drv}^out",
            ],
            check=False,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if plan.returncode:
            raise RuntimeError(f"Nix dry-run failed:\n{plan.stdout}")
        planned_drvs = {
            match.group(1)
            for line in plan.stdout.splitlines()
            if (match := re.match(r"^\s+(/nix/store/\S+\.drv)$", line))
        }
        needed = [
            target for target in candidates if target.split("^", 1)[0] in planned_drvs
        ]
        # A substitutable toplevel implies its whole closure is substitutable,
        # so realizing it would only download every runtime path.
        system_cached = system_drv not in planned_drvs

        status, body = client.read(FAILURES_KEY)
        if status == 200:
            previous_failures = set(body.decode().splitlines())
        elif status == 404:
            previous_failures = set()
        else:
            raise RuntimeError(f"failed-target state returned HTTP {status}")

        retry_failed = os.environ.get("RETRY_FAILED", "").lower() == "true"
        skipped = set() if retry_failed else set(needed) & previous_failures
        write_lines(NEXT_FAILURES, skipped)
        targets = [target for target in needed if target not in skipped]
        stats.attempted = len(targets)
        log(
            f"{len(candidates):,} packages belong to the system; "
            f"{len(candidates) - len(needed):,} are ready to download."
        )
    announce_plan(stats, targets, skipped, kernel_drv, system_cached)
    return targets, kernel_drv, package_paths, system_drv, system_cached


def announce_plan(
    stats: Stats,
    targets: list[str],
    skipped: set[str],
    kernel_drv: str,
    system_cached: bool,
) -> None:
    heading("What has to be done")
    if system_cached:
        log("Nothing: the whole system is in the caches.")
    elif not targets and not skipped:
        log("Every package is in the caches. Only the system is put together.")
    if targets:
        log(f"{len(targets)} package{'s' if len(targets) != 1 else ''} to build:")
    for target in sorted(
        targets, key=lambda target: (not is_kernel(target, kernel_drv), target)
    ):
        name = store_name(target)
        seconds = WATCHER.history.of(name).get("seconds")
        before = f"took {duration(seconds)} last time" if seconds else "first time"
        log(f"  • {name} ({before})")
    if any(is_kernel(target, kernel_drv) for target in targets):
        log(
            "The kernel is compiled first, which usually takes hours. "
            "Its progress is shown every 5 minutes."
        )
    for target in sorted(skipped):
        name = store_name(target)
        log(f"  ⏭ {name} is skipped: it failed before and has not changed since")
        stats.packages.append((name, "skipped", 0, ""))


def is_kernel(target: str, kernel_drv: str) -> bool:
    return target.split("^", 1)[0] == kernel_drv


def build_one(target: str, kernel_drv: str) -> tuple[str, int, float, str]:
    """Return the target, its exit status, the seconds it took and why it failed."""
    kernel = is_kernel(target, kernel_drv)
    # Leave time within the six-hour job for modules and publishing. Realize
    # dev as well as out so modules never compile the kernel on their timer.
    minutes = 270 if kernel else 45
    name, started = store_name(target), time.monotonic()
    log(f"▶ {name} started; it may take up to {duration(minutes * 60)}")
    result = WATCHER.run(
        [
            "timeout",
            "--signal=TERM",
            "--kill-after=2m",
            f"{minutes}m",
            "nix",
            "build",
            "--no-link",
            "--no-update-lock-file",
            "--option",
            "max-jobs",
            "1",
            "--option",
            "cores",
            "0" if kernel else "2",
            f"{kernel_drv}^*" if kernel else target,
        ]
    )
    reason = result.cause
    if result.status in TIMED_OUT:
        limit = duration(minutes * 60)
        reason = f"Stopped at its time limit of {limit}. The last lines:\n{reason}"
    if result.status:
        error(reason or "Nix gave no reason", f"{name} did not build")
    return target, result.status, time.monotonic() - started, reason


def build_packages(targets: list[str], kernel_drv: str, stats: Stats) -> None:
    failures = read_lines(NEXT_FAILURES)
    stats.attempted = 0
    if not targets:
        stats.failed = len(failures)
        return
    total = len(targets)
    heading(f"Build {total} package{'s' if total != 1 else ''}")
    kernel_targets = [target for target in targets if is_kernel(target, kernel_drv)]
    # A module build can start the kernel as a dependency, then kill it when
    # its shorter timeout expires. Finish all kernel outputs before workers
    # start, and do not let them retry a failed or deliberately skipped kernel.
    if kernel_targets:
        stats.attempted += len(kernel_targets)
        kernel = store_name(kernel_targets[0])
        _, status, seconds, reason = build_one(kernel_targets[0], kernel_drv)
        state = "failed" if status else "built"
        stats.packages.append((kernel, state, seconds, reason))
        if status:
            failures.update(kernel_targets)
            write_lines(NEXT_FAILURES, failures)
            stats.failed = len(failures)
            if total > len(kernel_targets):
                warning(
                    f"{total - len(kernel_targets)} other packages were not tried, "
                    "because some would compile the kernel again"
                )
            return
        stats.succeeded += len(kernel_targets)
        log(
            f"✓ [{len(kernel_targets)}/{total}] {kernel} is ready ({duration(seconds)})"
        )
        targets = [target for target in targets if target not in kernel_targets]
    elif any(is_kernel(target, kernel_drv) for target in failures):
        stats.failed = len(failures)
        warning("Nothing was built: the kernel failed before and has not changed since")
        return

    stats.attempted += len(targets)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {
            executor.submit(build_one, target, kernel_drv): target for target in targets
        }
        completed = len(kernel_targets)
        for future in as_completed(futures):
            target, status, seconds, reason = future.result()
            completed += 1
            name = store_name(target)
            state = "failed" if status else "built"
            stats.packages.append((name, state, seconds, reason))
            if status == 0:
                stats.succeeded += 1
                log(f"✓ [{completed}/{total}] {name} is ready ({duration(seconds)})")
                continue
            failures.add(target)
            log(f"✗ [{completed}/{total}] {name} failed ({duration(seconds)})")
    write_lines(NEXT_FAILURES, failures)
    stats.failed = len(failures)


def build_system(stats: Stats) -> bool:
    heading("Put the whole system together")
    started = time.monotonic()
    result = WATCHER.run(
        [
            "nix",
            "build",
            f"{SYSTEM}.config.system.build.toplevel",
            "--no-link",
            "--no-update-lock-file",
            # Dependencies outside the package list must also have a build limit.
            "--timeout",
            "7200",
        ]
    )
    took = duration(time.monotonic() - started)
    if result.status:
        stats.system = "❌ failed"
        stats.packages.append(
            ("The whole system", "failed", time.monotonic() - started, result.cause)
        )
        error(result.cause or "Nix gave no reason", "The whole system did not build")
        return False
    stats.system = f"✅ built in {took}"
    log(f"✓ The whole system is ready ({took})")
    return True


def store_hash(path: str) -> str:
    if not path.startswith("/nix/store/"):
        raise RuntimeError(f"not a Nix store path: {path}")
    digest = Path(path).name.split("-", 1)[0]
    if not STORE_HASH.fullmatch(digest):
        raise RuntimeError(f"invalid Nix store path: {path}")
    return digest


def list_cache_objects(client: CacheClient) -> dict[str, int]:
    objects = {}
    cursor = None
    seen_cursors = set()
    for _ in range(10000):
        page = client.admin(
            "GET", "cache-objects", **({"cursor": cursor} if cursor else {})
        )
        page_objects = page.get("objects")
        if not isinstance(page_objects, list):
            raise TypeError("cache object listing returned invalid objects")
        for item in page_objects:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("key"), str)
                or not isinstance(item.get("size"), int)
                or item["size"] < 0
            ):
                raise RuntimeError("cache object listing returned invalid metadata")
            objects[item["key"]] = item["size"]
        cursor = page.get("cursor")
        if cursor is None:
            return objects
        if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
            raise RuntimeError("cache object listing returned an invalid cursor")
        seen_cursors.add(cursor)
    raise RuntimeError("cache object listing exceeded 10,000 pages")


def nar_for_narinfo(client: CacheClient, key: str) -> str:
    status, body = client.read(key)
    if status != 200:
        raise RuntimeError(f"active narinfo {key} returned HTTP {status}")
    urls = [
        line[5:].strip()
        for line in body.decode().splitlines()
        if line.startswith("URL: ")
    ]
    if len(urls) != 1 or not NAR_KEY.fullmatch(urls[0]):
        raise RuntimeError(f"active narinfo {key} has no valid NAR URL")
    return urls[0]


def current_build_paths(system_drv: str) -> set[str]:
    requisites = set(
        run(["nix-store", "--query", "--requisites", system_drv]).stdout.splitlines()
    )
    derivations = sorted(path for path in requisites if path.endswith(".drv"))
    # The derivation closure contains source paths, but not the outputs of
    # build-time dependencies. Keep those outputs so a future runner can
    # substitute them if an otherwise cached downstream path changes. Every
    # runtime path is one of these sources or outputs, so this also covers the
    # system closure without realizing the system on this runner.
    paths = requisites - set(derivations)
    for start in range(0, len(derivations), 200):
        paths.update(
            run(
                [
                    "nix-store",
                    "--query",
                    "--outputs",
                    *derivations[start : start + 200],
                ]
            ).stdout.splitlines()
        )
    return paths


def parse_hashes(body: bytes) -> set[str]:
    """Return nothing unless every line is a store hash."""
    hashes = set(body.decode(errors="replace").split())
    return hashes if all(map(STORE_HASH.fullmatch, hashes)) else set()


def upload_live_hashes(client: CacheClient, hashes: set[str]) -> None:
    client.upload_metadata(LIVE_KEY, "".join(f"{item}\n" for item in sorted(hashes)))


def announce_live_hashes(client: CacheClient, hashes: set[str]) -> None:
    """Call before uploading. Another configuration may prune before this run
    succeeds, or after it failed, so the list covers the old and the new."""
    status, body = client.read(LIVE_KEY)
    if status not in (200, 404):
        raise RuntimeError(f"live list returned HTTP {status}")
    upload_live_hashes(
        client, hashes | (parse_hashes(body) if status == 200 else set())
    )


def other_live_hashes(client: CacheClient) -> set[str] | None:
    """What the other configurations need, or None if that is not known."""
    hashes: set[str] = set()
    for configuration in CONFIGURATIONS:
        if configuration == CONFIGURATION:
            continue
        status, body = client.read(state_key(configuration, "live-hashes"))
        # The list is written before anything is uploaded, so with no list and
        # no other state there is nothing of it to lose.
        if status == 404 and all(
            client.read(state_key(configuration, name))[0] == 404
            for name in STATE_NAMES
        ):
            continue
        theirs = parse_hashes(body) if status == 200 else set()
        if not theirs:
            problem = "is not a list of store hashes" if status == 200 else "failed"
            warning(
                f"Nothing is removed from the cache: the live list of "
                f"{configuration} {problem} (HTTP {status}), and its packages "
                "could be deleted. Its next run writes the list."
            )
            return None
        hashes |= theirs
    return hashes


def live_set(
    client: CacheClient, stats: Stats, package_paths: set[str], system_drv: str
) -> tuple[set[str], set[str]]:
    """Return the evaluation-time paths and the store hashes of all that is needed."""
    status, body = client.read(EVALUATION_MANIFEST_KEY)
    # Evaluation-time builds may be absent on a warm run, but paths from
    # an older flake.lock must not pin obsolete dependencies forever.
    if status == 200 and stats.generation == "current":
        previous_evaluation = set(body.decode().splitlines())
    elif status in (200, 404):
        previous_evaluation = set()
    else:
        raise RuntimeError(f"evaluation path manifest returned HTTP {status}")
    evaluation = previous_evaluation | read_lines(EVALUATION_PATHS)
    build_paths = current_build_paths(system_drv)
    live_hashes = {
        store_hash(path) for path in build_paths | evaluation | package_paths
    }
    log(f"The system and its build tools are {len(live_hashes):,} packages.")
    return evaluation, live_hashes


def prune_obsolete_cache(
    client: CacheClient,
    stats: Stats,
    system_drv: str,
    evaluation: set[str],
    live_hashes: set[str],
) -> None:
    with group("Remove what no system needs any more from the cache"):
        # The live set derives from the system derivation and flake.lock, and
        # only uploads add objects. If none of them changed, pruning is a no-op,
        # unless a failed run left more in the live list. Other configurations
        # prune after their own changes.
        status, body = client.read(PRUNED_SYSTEM_KEY)
        if status not in (200, 404):
            raise RuntimeError(f"pruned system marker returned HTTP {status}")
        if (
            status == 200
            and body.decode().strip() == system_drv
            and stats.generation == "current"
            and stats.uploaded == 0
        ):
            status, body = client.read(LIVE_KEY)
            if status == 200 and parse_hashes(body) == live_hashes:
                log("Nothing changed since the last time.")
                return

        client.upload_metadata(
            EVALUATION_MANIFEST_KEY,
            "".join(f"{path}\n" for path in sorted(evaluation)),
        )
        others = other_live_hashes(client)
        if others is None:
            return
        keep = live_hashes | others

        objects = list_cache_objects(client)
        narinfos = {
            key
            for key in objects
            if key.endswith(".narinfo")
            and STORE_HASH.fullmatch(key.removesuffix(".narinfo"))
        }
        active_narinfos = sorted(
            key for key in narinfos if key.removesuffix(".narinfo") in keep
        )
        with ThreadPoolExecutor(max_workers=8) as executor:
            active_nars = set(
                executor.map(lambda key: nar_for_narinfo(client, key), active_narinfos)
            )
        obsolete_narinfos = sorted(narinfos - set(active_narinfos))
        obsolete_nars = sorted(
            key for key in objects if NAR_KEY.fullmatch(key) and key not in active_nars
        )

        # Withdraw stale narinfos before removing their archives. A failed batch
        # leaves only orphan NARs, which the next refresh can remove.
        for keys in (obsolete_narinfos, obsolete_nars):
            for start in range(0, len(keys), 1000):
                batch = keys[start : start + 1000]
                result = client.admin("POST", "prune-cache", data={"keys": batch})
                if result.get("deleted") != len(batch):
                    raise RuntimeError(
                        "cache prune reported an unexpected deletion count"
                    )
                stats.pruned += len(batch)
                stats.pruned_bytes += sum(objects[key] for key in batch)

        upload_live_hashes(client, live_hashes)
        client.upload_metadata(PRUNED_SYSTEM_KEY, system_drv + "\n")
        log(
            f"Removed {len(obsolete_narinfos):,} old packages "
            f"({readable_size(stats.pruned_bytes)})."
        )


def load_history(client: CacheClient) -> None:
    """Earlier build times only make the log better, so never fail over them."""
    try:
        status, body = client.read(HISTORY_KEY)
        WATCHER.history = History(body.decode() if status == 200 else "")
    except (RuntimeError, UnicodeDecodeError) as exception:
        warning(f"Earlier build times could not be read: {exception}")


def save_history(client: CacheClient) -> None:
    if not WATCHER.history.changed:
        return
    try:
        client.upload_metadata(HISTORY_KEY, WATCHER.history.dump() + "\n")
    except RuntimeError as exception:
        warning(f"Build times could not be saved: {exception}")


def run_pipeline() -> None:
    # An unlisted one would not be protected from the others' pruning.
    if CONFIGURATION not in CONFIGURATIONS:
        raise RuntimeError(f"Unknown NIX_CACHE_CONFIGURATION: {CONFIGURATION}")
    for name in ("NIX_CACHE_SIGNING_KEY", "NIX_CACHE_WRITE_TOKEN"):
        if not os.environ.get(name):
            raise RuntimeError(f"Missing {name} secret")

    for state_file in (BUILT_PATHS, EVALUATION_PATHS, UPLOADED_PATHS, NEXT_FAILURES):
        state_file.unlink(missing_ok=True)
    # Before any evaluation: import-from-derivation builds run the post-build
    # hook, which can only append to an existing file.
    BUILT_PATHS.write_text("")

    stats = Stats()
    client = CacheClient()
    publish_lock = threading.Lock()
    uploader = None
    failure_state_ready = False
    system_drv = ""
    evaluation: set[str] = set()
    live_hashes: set[str] = set()
    announced = False
    lock_digest = ""
    pipeline_error = None
    final_upload_error = None
    log(f"Commit: {commit_title()}")
    try:
        lock_digest = check_generation(client, stats)
        load_history(client)
        with group("Set up the caches of the configuration"):
            configure_nix()
        targets, kernel_drv, package_paths, system_drv, system_cached = (
            evaluate_targets(client, stats)
        )
        evaluation, live_hashes = live_set(client, stats, package_paths, system_drv)
        announce_live_hashes(client, live_hashes)
        announced = True
        uploader = IncrementalUploader(client, stats, publish_lock)
        uploader.start()
        WATCHER.start()
        build_packages(targets, kernel_drv, stats)
        failure_state_ready = True
        # Otherwise the system build retries failed/skipped packages, bypassing
        # their time limits and the persisted failure list.
        if stats.failed:
            names = [name for name, state, *_ in stats.packages if state != "built"]
            raise RuntimeError(
                f"Did not build: {listed(names)}\n"
                "Later runs skip these until they change. "
                "To try them again, start this workflow by hand."
            )
        if system_cached:
            stats.system = "✅ was in the caches"
        elif not build_system(stats):
            raise RuntimeError("The whole system did not build")
    except Exception as exception:  # noqa: BLE001 - final upload must run on any failure.
        pipeline_error = exception
    finally:
        WATCHER.stop()
        heading("Finish the cache")
        if uploader is not None:
            uploader.stop()
        save_history(client)
        try:
            # A run that failed early still uploads what evaluation built.
            if not announced and (built := selected_built_paths()):
                announce_live_hashes(client, {store_hash(path) for path in built})
            publish(
                client,
                stats,
                publish_lock,
                include_failure_state=failure_state_ready,
            )
        except Exception as exception:  # noqa: BLE001 - preserve the pipeline failure.
            final_upload_error = exception

        if pipeline_error is None and final_upload_error is None:
            try:
                prune_obsolete_cache(client, stats, system_drv, evaluation, live_hashes)
                client.upload_metadata(LOCK_DIGEST_KEY, lock_digest + "\n")
                stats.generation = "current"
                log("✓ The cache holds the whole system of this commit")
            except Exception as exception:  # noqa: BLE001 - report metadata upload failures.
                final_upload_error = exception
        if pipeline_error is not None and final_upload_error is not None:
            warning(f"Final cache upload also failed: {final_upload_error}")
        stats.error = str(pipeline_error or final_upload_error or "").split("\n")[0]
        stats.write_summary()
        client.close()

    if pipeline_error is not None:
        raise pipeline_error
    if final_upload_error is not None:
        raise final_upload_error


def main() -> int:
    if os.environ.get("DRV_PATH") and os.environ.get("OUT_PATHS"):
        record_built_paths()
        return 0
    try:
        run_pipeline()
    except Exception as exception:  # noqa: BLE001 - render a concise CI annotation.
        error(str(exception))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
