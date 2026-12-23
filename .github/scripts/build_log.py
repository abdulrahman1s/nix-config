"""Turn Nix's event log into a build log that people can follow.

Nix prints a line for every package it copies and nothing while it compiles.
This prints the opposite: one line for a long build when it ends, one every few
minutes while it runs, and downloads as a single sum.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

LOGS = Path("/tmp/nix-cache-build-logs")  # of failed builds; uploaded by the workflow
SHORT = 10  # seconds; quicker builds are only counted
FIRST_REPORT, REPORT = 60, 300  # seconds between signs of life
KEPT = 400  # log lines of a build held in memory
FORGET = 120 * 86400  # seconds after which an unused build time is dropped
COPY, TRANSFER, BUILD = 100, 101, 105  # activities in Nix's log
LOG_LINE, PHASE, PROGRESS = 101, 104, 105  # results in Nix's log
SUSPECT = re.compile(
    r"\berror\b|\bfatal\b|undefined reference|No such file|\bFAILED\b|cannot find|not found|panicked",
    re.IGNORECASE,
)
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def escape(message: str) -> str:
    return message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def log(message: str) -> None:
    print(message, flush=True)


def warning(message: str) -> None:
    log(f"::warning::{escape(message)}")


def error(message: str, title: str = "") -> None:
    name = (
        " title=" + escape(title).replace(":", "%3A").replace(",", "%2C")
        if title
        else ""
    )
    log(f"::error{name}::{escape(message)}")


def heading(title: str) -> None:
    log(f"\n\x1b[1;36m━━ {title} ━━\x1b[0m")


def duration(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    if minutes >= 60:
        return f"{minutes // 60} h {minutes % 60} min"
    if minutes:
        return f"{minutes} min {rest} s" if rest else f"{minutes} min"
    return f"{rest} s"


def size(count: float) -> str:
    for unit in ("B", "KiB", "MiB"):
        if count < 1024:
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.2f} GiB"


def listed(names: list[str], most: int = 6) -> str:
    more = f" and {len(names) - most} more" if len(names) > most else ""
    return ", ".join(names[:most]) + more


def store_name(path: str) -> str:
    """The name of a store path or derivation, without its hash."""
    name = Path(path.split("^", 1)[0]).name.removesuffix(".drv")
    return name.split("-", 1)[1] if "-" in name else name


def family(name: str) -> str:
    """The name without its version, so that build times outlive updates."""
    return re.sub(r"-v?\d+(\.\w+)+.*$|-\d[^-]*$", "", name) or name


@dataclass
class Build:
    name: str
    started: float
    phase: str = ""
    lines: int = 0
    tail: deque = field(default_factory=lambda: deque(maxlen=KEPT))
    file: Path | None = None


@dataclass
class Result:
    status: int
    errors: list[str]  # what Nix itself said
    cause: str = ""  # the lines that tell most about a failure


class History:
    """How long builds took before: {family: {seconds, lines, seen}}."""

    def __init__(self, text: str = "") -> None:
        self.changed = False
        try:
            saved = json.loads(text)
            self.known = {
                name: {key: int(entry[key]) for key in ("seconds", "lines", "seen")}
                for name, entry in saved.items()
            }
        except (ValueError, KeyError, TypeError, AttributeError):
            self.known = {}

    def of(self, name: str) -> dict:
        return self.known.get(family(name), {})

    def add(self, build: Build, seconds: float) -> None:
        self.known[family(build.name)] = {
            "seconds": int(seconds),
            "lines": build.lines,
            "seen": int(time.time()),
        }
        self.changed = True

    def dump(self) -> str:
        oldest = time.time() - FORGET
        return json.dumps(
            {
                name: entry
                for name, entry in sorted(self.known.items())
                if entry["seen"] > oldest
            }
        )


def outlook(build: Build, seconds: float, before: dict) -> str:
    """How far a build is, judged by the last time it was built."""
    if not before:
        return ""
    if before["lines"] >= 200 and build.lines >= 20:
        # The compiler prints a line per file, which beats comparing times:
        # every runner has a different speed.
        share = min(0.99, build.lines / before["lines"])
        left = (
            f", about {duration(max(60, seconds * (1 - share) / share))} left"
            if share > 0.05
            else ""
        )
        return f"about {share:.0%} done{left}"
    return f"took {duration(before['seconds'])} last time"


def cause(lines: list[str]) -> str:
    """The most telling lines of a failed build."""
    lines = [line.strip() for line in lines if line.strip()]
    found = [line for line in lines[-200:] if SUSPECT.search(line)]
    return "\n".join(found[:4] or lines[-4:])[:1200]


class Watcher:
    """Runs Nix commands, several at once, and reports on all their builds."""

    def __init__(self) -> None:
        self.history = History()
        self.lock = threading.RLock()
        self.builds: dict[tuple, Build] = {}  # running now
        self.ended: dict[int, list[tuple[Build, float]]] = {}  # until their Nix ends
        self.copies: dict[tuple, tuple[str, int]] = {}  # {copy: (cache, bytes)}
        self.finished: list[tuple[str, float]] = []  # long builds of this run
        self.short = 0
        self.stopping = threading.Event()
        self.thread: threading.Thread | None = None

    # ── Signs of life ────────────────────────────────────────

    def start(self) -> None:
        self.stopping.clear()
        self.thread = threading.Thread(
            target=self._loop, name="build-reporter", daemon=True
        )
        self.thread.start()

    def stop(self) -> None:
        self.stopping.set()
        if self.thread:
            self.thread.join()

    def _loop(self) -> None:
        wait = FIRST_REPORT
        while not self.stopping.wait(wait):
            for line in self.report():
                log(line)
            wait = REPORT

    def report(self) -> list[str]:
        now = time.monotonic()
        with self.lock:
            lines = []
            for build in sorted(self.builds.values(), key=lambda build: build.started):
                seconds = now - build.started
                if seconds < SHORT:
                    continue
                last = build.tail[-1].strip()[:90] if build.tail else ""
                parts = (
                    build.name,
                    duration(seconds),
                    outlook(build, seconds, self.history.of(build.name)),
                    build.phase,
                    f"{build.lines:,} log lines" if build.lines else "",
                    last,
                )
                lines.append("⏳ " + " · ".join(part for part in parts if part))
            if not lines and self.copies:
                lines.append(f"⏳ Downloading: {self.downloads()}")
        return [*lines, f"   {machine()}"] if lines else []

    def downloads(self, copies: dict | None = None) -> str:
        caches: dict[str, list[int]] = {}
        for cache, count in (self.copies if copies is None else copies).values():
            entry = caches.setdefault(cache, [0, 0])
            entry[0] += 1
            entry[1] += count
        return ", ".join(
            f"{number:,} packages ({size(count)}) from {cache}"
            for cache, (number, count) in sorted(
                caches.items(), key=lambda item: -item[1][1]
            )
        )

    # ── Running Nix ──────────────────────────────────────────

    def run(self, command: list[str]) -> Result:
        """Run a `nix build`, reporting its builds as they end."""
        process = subprocess.Popen(
            [*command, "--log-format", "internal-json"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        errors: list[str] = []
        with process:
            for line in process.stderr:
                self._line(process.pid, line.rstrip("\n"), errors)
        status = process.returncode
        return self._end(process.pid, status, errors)

    def _line(self, pid: int, line: str, errors: list[str]) -> None:
        if not line.startswith("@nix "):
            if line.strip():
                errors.append(ANSI.sub("", line))
            return
        try:
            event = json.loads(line[5:])
        except ValueError:
            return
        key, action, kind = (
            (pid, event.get("id")),
            event.get("action"),
            event.get("type"),
        )
        with self.lock:
            if action == "msg" and event.get("level", 9) <= 1:
                text = ANSI.sub("", event.get("msg", ""))
                if event["level"] == 0:
                    errors.append(text)
            elif action == "start" and kind == BUILD:
                self.builds[key] = Build(
                    store_name(event["fields"][0]), time.monotonic()
                )
            elif action == "start" and kind == COPY:
                self.copies[key] = (
                    event["fields"][1].split("//")[-1].split("/")[0].split("?")[0],
                    0,
                )
            elif action == "result" and key in self.copies and kind == PROGRESS:
                self.copies[key] = self.copies[key][0], event["fields"][0]
            elif action == "result" and key in self.builds:
                build = self.builds[key]
                if kind == LOG_LINE:
                    self._keep(build, ANSI.sub("", str(event["fields"][0])))
                elif kind == PHASE:
                    build.phase = str(event["fields"][0])
            elif action == "stop" and key in self.builds:
                self._stopped(key)

    def _keep(self, build: Build, text: str) -> None:
        build.lines += 1
        build.tail.append(text)
        if build.file is None:
            LOGS.mkdir(parents=True, exist_ok=True)
            build.file = (
                LOGS
                / f"{re.sub(r'[^A-Za-z0-9._+-]', '_', build.name)[:120]}-{id(build):x}.log"
            )
        with build.file.open("a") as output:
            output.write(text + "\n")

    def _stopped(self, key: tuple) -> None:
        """A build ended; whether well is only known when Nix ends."""
        build = self.builds.pop(key)
        self.ended.setdefault(key[0], []).append(
            (build, time.monotonic() - build.started)
        )

    def _end(self, pid: int, status: int, errors: list[str]) -> Result:
        with self.lock:
            now = time.monotonic()
            ended = self.ended.pop(pid, [])
            # Still open when a time limit ended Nix.
            cut = [self.builds.pop(key) for key in list(self.builds) if key[0] == pid]
            copies = {
                key: self.copies.pop(key) for key in list(self.copies) if key[0] == pid
            }
            failed = (
                set()
                if not status
                else {
                    store_name(path)
                    for text in errors
                    for path in re.findall(r"/nix/store/[^\s'\"^]+\.drv", text)
                    if not re.search(r"dependency failed|dependencies failed", text)
                }
            )
            broken = [build for build, _seconds in ended if build.name in failed] + cut
            if status and not broken and ended:
                broken = [ended[-1][0]]
            quick = 0
            for build, seconds in ended:
                if build in broken:
                    continue
                if build.file:
                    build.file.unlink(missing_ok=True)
                if seconds < SHORT:
                    quick += 1
                    continue
                before = self.history.of(build.name)
                log(
                    f"✓ {build.name} built in {duration(seconds)}"
                    + (f" ({duration(before['seconds'])} last time)" if before else "")
                )
                self.finished.append((build.name, seconds))
                self.history.add(build, seconds)
            self.short += quick
            if quick:
                log(
                    f"✓ {quick} quick build{'s' if quick != 1 else ''} (settings and small packages)"
                )
            if copies:
                log(f"↓ Downloaded {self.downloads(copies)}")
            reason = ""
            for build in broken:
                reason = reason or cause(list(build.tail))
                log(
                    f"::group::✗ {build.name}: last {len(build.tail)} of {build.lines} log lines"
                    f"{' (stopped after ' + duration(now - build.started) + ')' if build in cut else ''}"
                )
                for text in build.tail:
                    log(text.replace("::", ": :", 1) if text.startswith("::") else text)
                log("::endgroup::")
            if status and not reason:
                reason = cause([line for text in errors for line in text.splitlines()])
        return Result(status, errors, reason)


def machine() -> str:
    """How busy the runner is."""
    memory = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            name, _, value = line.partition(":")
            memory[name] = int(value.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        memory = {}
    total, free = memory.get("MemTotal", 0), memory.get("MemAvailable", 0)
    return (
        f"Runner: {os.getloadavg()[0]:.1f} of {os.cpu_count()} cores busy · "
        f"{size(total - free)} of {size(total)} memory used · {size(shutil.disk_usage('/').free)} disk free"
    )
