#!/usr/bin/env -S python3 -B
"""The nightly update: newer apps and flake inputs, committed when they evaluate.

One broken part must not hold the rest back. What breaks keeps its old version,
the rest is committed, and `held` tells the workflow what was left out.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from build_log import duration, error, heading, listed, log, warning

PINS, LOCK = Path("nix-packages/versions.json"), Path("flake.lock")
APPS, INPUTS = "app versions", "flake inputs"
FILES = {APPS: PINS, INPUTS: LOCK}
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


def app_changes(old: dict, new: dict) -> list[tuple[str, str, str]]:
    changes = []
    for name, entry in sorted(new.items()):
        was = old.get(name)
        if was == entry:
            continue
        versions = [
            str(pin.get("version", "?")) if isinstance(pin, dict) else "new"
            for pin in (was, entry)
        ]
        if versions[0] == versions[1]:
            versions[1] += " (new file)"
        changes.append((name, *versions))
    return changes


def message(
    inputs: list[tuple[str, str, str]], apps: list[tuple[str, str, str]]
) -> str:
    """The commit message; the App Updates window shows its title."""
    main = [change for change in inputs if change[0] in FIRST]
    ordered = main + apps + [change for change in inputs if change not in main]
    if not ordered:
        return "Update indirect flake inputs"
    names = [
        name if (name, old, new) in inputs and name != "nixpkgs" else f"{name} {new}"
        for name, old, new in ordered
    ]
    shown = names[:3]
    if rest := len(names) - len(shown):
        title = f"Update {', '.join(shown)} and {rest} more"
    else:
        title = (
            "Update " + ", ".join(shown[:-1]) + " and " * (len(shown) > 1) + shown[-1]
        )
    parts = [title]
    for kind, changes in (("Apps", apps), ("Flake inputs", inputs)):
        if changes:
            lines = [f"- {name}: {old} → {new}" for name, old, new in changes]
            parts.append("\n".join([f"{kind}:", *lines]))
    return "\n\n".join(parts) + "\n"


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


def update() -> tuple[dict[str, str], dict[str, str]]:
    """Return the new file contents by kind, and why anything was held back."""
    old = {kind: path.read_text() for kind, path in FILES.items()}
    held = {}

    def restore(kind: str) -> None:
        FILES[kind].write_text(old[kind])

    heading("Look for new app versions")
    if not attempt(["bash", "nix-packages/update.sh"], tries=2):
        held[APPS] = "Looking for new versions failed; see the log"
        restore(APPS)
    heading("Update the flake inputs")
    if not attempt(["nix", "flake", "update"], tries=3):
        held[INPUTS] = "nix flake update failed; see the log"
        restore(INPUTS)

    new = {kind: path.read_text() for kind, path in FILES.items()}
    changed = [kind for kind in FILES if new[kind] != old[kind]]
    if not changed:
        return {}, held
    heading("Check that the configuration still works")
    reason = evaluates()
    if not reason:
        return {kind: new[kind] for kind in changed}, held
    # Find the part that works without the other.
    for kept in changed if len(changed) > 1 else []:
        (other,) = (kind for kind in changed if kind != kept)
        log(f"Trying the new {kept} with the old {other}")
        restore(other)
        FILES[kept].write_text(new[kept])
        if not evaluates():
            held[other] = reason
            return {kept: new[kept]}, held
    for kind in changed:
        restore(kind)
        held[kind] = reason
    return {}, held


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


def write_summary(text: str, held: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    title, _, body = text.partition("\n\n")
    lines = [f"### {'✅' if not held else '⚠️'} {title}", "", body, ""]
    for kind, reason in held.items():
        shown = reason.replace("```", "` ` `")
        lines += [f"**The {kind} were held back**", "", "```text", shown, "```", ""]
    with Path(path).open("a") as summary:
        summary.write("\n".join(lines))


def main() -> int:
    new, held = update()
    text = "Everything is already up to date"
    if new:
        text = message(
            input_changes(committed(LOCK), json.loads(LOCK.read_text())),
            app_changes(committed(PINS), json.loads(PINS.read_text())),
        )
    elif held:
        text = "Nothing was updated"
    heading("Result")
    log(text)
    for kind, reason in held.items():
        warning(f"The {kind} were held back and keep their old versions.\n{reason}")
    if new:
        subprocess.run(
            ["git", "add", "--", *(str(FILES[kind]) for kind in new)], check=True
        )
        subprocess.run(["git", *AUTHOR, "commit", "--quiet", "-m", text], check=True)
        if not push():
            error("The update could not be pushed to GitHub")
            return 1
    write_output("held", listed(list(held)).replace(", ", " and "))
    write_summary(text, held)
    return 0


if __name__ == "__main__":
    sys.exit(main())
