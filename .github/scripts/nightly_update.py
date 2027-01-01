#!/usr/bin/env -S python3 -B
"""The nightly update: newer flake inputs, committed when they evaluate.

`held` tells the workflow when they did not and keep their old versions. Apps
in added-apps/ move only through Nixbox, on the machine itself.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from build_log import duration, error, heading, log, warning

LOCK = Path("flake.lock")
INPUTS = "flake inputs"
SYSTEM = ".#nixosConfigurations.default.config.system.build.toplevel.drvPath"
FIRST = ("nixpkgs", "nix-cachyos-kernel")  # named first in the commit title
AUTHOR = (
    "-c",
    "user.name=github-actions[bot]",
    "-c",
    "user.email=41898282+github-actions[bot]@users.noreply.github.com",
)


def day(locked: dict) -> str:
    return datetime.fromtimestamp(locked.get("lastModified", 0), UTC).date().isoformat()


def input_changes(old: dict, new: dict) -> list[tuple[str, str, str]]:
    """[(name, old, new)] of the inputs that flake.nix names itself."""

    def locked(lock: dict) -> dict:
        nodes = lock["nodes"]
        return {
            name: nodes[node].get("locked", {})
            for name, node in nodes["root"].get("inputs", {}).items()
            if isinstance(node, str)
        }

    before, after, changes = locked(old), locked(new), []
    for name in sorted(after, key=lambda name: (name not in FIRST, name)):
        was, now = before.get(name), after[name]
        if was == now:
            continue
        old_day, new_day = day(was) if was else "new", day(now)
        if old_day == new_day:  # two versions of one day
            old_day += f" ({(was or {}).get('rev', '?')[:7]})"
            new_day += f" ({now.get('rev', '?')[:7]})"
        changes.append((name, old_day, new_day))
    return changes


def message(inputs: list[tuple[str, str, str]]) -> str:
    """The commit message; the Nixbox window shows its title."""
    if not inputs:
        return "Update indirect flake inputs"
    names = [f"{name} {new}" if name == "nixpkgs" else name for name, _, new in inputs]
    shown = names[:3]
    if rest := len(names) - len(shown):
        title = f"Update {', '.join(shown)} and {rest} more"
    else:
        title = (
            "Update " + ", ".join(shown[:-1]) + " and " * (len(shown) > 1) + shown[-1]
        )
    lines = [f"- {name}: {old} → {new}" for name, old, new in inputs]
    return "\n\n".join([title, "\n".join(["Flake inputs:", *lines])]) + "\n"


# ── Running it ───────────────────────────────────────────────


def attempt(command: list[str], tries: int = 1) -> bool:
    for number in range(1, tries + 1):
        if subprocess.run(command, check=False).returncode == 0:
            return True
        if number < tries:
            log(f"That failed; trying again in {number * 15} s ({number}/{tries}).")
            time.sleep(number * 15)
    return False


def evaluates() -> str:
    """Nothing when the configuration evaluates, otherwise the error."""
    started = time.monotonic()
    result = subprocess.run(
        ["nix", "eval", "--raw", SYSTEM, "--no-update-lock-file"],
        check=False,
        capture_output=True,
        text=True,
    )
    took = duration(time.monotonic() - started)
    if result.returncode == 0:
        log(f"✓ The configuration works ({took})")
        return ""
    # The trace comes first; what went wrong is at the end.
    text = result.stderr
    reason = text[text.rfind("error:") :].strip()[:1200] or "Nix gave no reason"
    log(f"✗ The configuration has an error ({took}): {reason}")
    return reason


def update() -> tuple[str, str]:
    """Return the new lock file, if any, and why it was held back."""
    old = LOCK.read_text()
    heading("Update the flake inputs")
    if not attempt(["nix", "flake", "update"], tries=3):
        LOCK.write_text(old)
        return "", "nix flake update failed; see the log"
    new = LOCK.read_text()
    if new == old:
        return "", ""
    heading("Check that the configuration still works")
    if reason := evaluates():
        LOCK.write_text(old)
        return "", reason
    return new, ""


def committed(path: Path) -> dict:
    result = subprocess.run(
        ["git", "show", f"HEAD:{path}"], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def push() -> bool:
    for _ in range(3):
        if attempt(["git", "push"]):
            return True
        # Something else was pushed while this ran.
        if not attempt(["git", *AUTHOR, "pull", "--rebase"]):
            return False
    return False


def write_output(name: str, value: str) -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with Path(path).open("a") as output:
            output.write(f"{name}={value}\n")


def write_summary(text: str, held: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    title, _, body = text.partition("\n\n")
    lines = [f"### {'✅' if not held else '⚠️'} {title}", "", body, ""]
    if held:
        shown = held.replace("```", "` ` `")
        lines += [f"**The {INPUTS} were held back**", "", "```text", shown, "```", ""]
    with Path(path).open("a") as summary:
        summary.write("\n".join(lines))


def main() -> int:
    new, held = update()
    text = "Everything is already up to date"
    if new:
        text = message(input_changes(committed(LOCK), json.loads(new)))
    elif held:
        text = "Nothing was updated"
    heading("Result")
    log(text)
    if held:
        warning(f"The {INPUTS} were held back and keep their old versions.\n{held}")
    if new:
        subprocess.run(["git", "add", "--", str(LOCK)], check=True)
        subprocess.run(["git", *AUTHOR, "commit", "--quiet", "-m", text], check=True)
        if not push():
            error("The update could not be pushed to GitHub")
            return 1
    write_output("held", INPUTS if held else "")
    write_summary(text, held)
    return 0


if __name__ == "__main__":
    sys.exit(main())
