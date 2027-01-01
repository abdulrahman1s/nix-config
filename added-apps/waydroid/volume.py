"""Makes Android's media volume and its slider on the desktop one and the same.

Runs as root, only to open a shell in Android; from there it accepts nothing but the
volume. The desktop's slider is the volume of the "android" output of the sound server
in waydroid-session. It alone changes the loudness: module.nix takes that away from
Android's own slider, or the sound would be turned down twice.
"""
import json
import os
import re
import select
import subprocess
import time
from pathlib import Path

ANDROID = Path(os.environ["ANDROID"])  # exists while Android runs
SHELL = json.loads(os.environ["SHELL_COMMAND"])
PACTL = [os.environ["PACTL"], "--server=unix:" + os.environ["SOUND"]]
AS_USER = {"user": os.environ["SOUND_USER"], "group": "nogroup", "extra_groups": []} if "SOUND_USER" in os.environ else {}
PIPES = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}


class Gone(Exception):
    """Android or its sound server is not there (yet)."""


def pactl(*args):
    result = subprocess.run([*PACTL, *args], **AS_USER, capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise Gone
    return result.stdout


def desktop_volume():
    found = re.search(r"(\d+)%", pactl("get-sink-volume", "android"))
    if not found:
        raise Gone
    return int(found[1])


def android_volume(shell, index=None):
    """Android's volume and its maximum, after setting it to index."""
    change = "" if index is None else f"--set {index} "
    try:
        shell.stdin.write(f"cmd media_session volume --stream 3 {change}--get </dev/null 2>&1; echo; echo END\n".encode())
        shell.stdin.flush()
    except OSError:
        raise Gone
    found = None
    # Waits here for as long as Android is paused.
    while (line := shell.stdout.readline(4096)) != b"END\n":
        if not line:
            raise Gone
        found = re.search(rb"volume is (\d{1,3}) in range \[\d+\.\.([1-9]\d{0,2})\]", line) or found
    if not found:
        raise Gone  # still starting
    return min(int(found[1]), int(found[2])), int(found[2])


def sync(shell, events):
    known, highest = android_volume(shell)
    wanted = None  # what the desktop's slider last asked for: at the start, it decides
    changed = True
    while True:
        if changed:
            percent = min(desktop_volume(), 100)
            index = max(round(percent * highest / 100), 1 if percent else 0)
            if index != wanted:
                wanted = index
                known, highest = android_volume(shell, index)
        else:
            index, highest = android_volume(shell)
            if index != known:
                known = wanted = index
                pactl("set-sink-volume", "android", f"{round(index * 100 / highest)}%")

        changed = False
        while select.select([events.stdout], [], [], 0 if changed else 1)[0]:
            text = os.read(events.stdout.fileno(), 65536)
            if not text:
                raise Gone
            changed = changed or b"'change' on sink #" in text


while ANDROID.exists():
    started = []
    try:
        started.append(subprocess.Popen([*PACTL, "subscribe"], **AS_USER, **PIPES))
        started.append(subprocess.Popen(SHELL, **PIPES))
        sync(started[1], started[0])
    except (Gone, subprocess.TimeoutExpired):
        pass
    finally:
        for process in started:
            process.kill()
            process.wait()
    time.sleep(2)
