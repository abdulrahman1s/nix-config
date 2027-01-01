"""Keeps Android fast while it runs: its own processor thread, priority, no swap.

Runs as root for as long as Android's control group exists. The thread is locked
only while Android is awake: not while pause.py has paused it, nor after it stopped.
"priority.py unlock" gives the thread back, whatever ended this program.
"""
import json
import os
import select
import sys
from pathlib import Path

GROUPS = Path(os.environ.get("GROUPS_ROOT", "/sys/fs/cgroup"))
ANDROID = GROUPS / os.environ["ANDROID"]
OTHERS = json.loads(os.environ["OTHERS"])  # group: threads it normally has, "" for all
THREAD = int(os.environ["THREAD"])


def threads(text):
    found = set()
    for part in text.replace(",", " ").split():
        first, _, last = part.partition("-")
        found |= set(range(int(first), int(last or first) + 1))
    return found


def set_others(locked):
    for name, normal in OTHERS.items():
        file = GROUPS / name / "cpuset.cpus"
        if not file.exists():
            continue
        wanted = threads(normal)
        if locked:
            wanted = (wanted or set(range(os.cpu_count()))) - {THREAD}
        if threads(file.read_text()) != wanted:
            file.write_text(",".join(map(str, sorted(wanted))) or "\n")


def main():
    # The thread is no use to Android if it waits behind compilers on the others:
    # the priority is what prevents lag, on every thread.
    (ANDROID / "cpu.weight").write_text("1000")
    (ANDROID / "cpuset.cpus").write_text(",".join(map(str, sorted(threads(os.environ["ANDROID_CPUS"])))))
    (ANDROID / "memory.swap.max").write_text("0")

    with open(ANDROID / "cgroup.events") as events:
        poll = select.poll()
        poll.register(events, select.POLLPRI)
        while True:
            events.seek(0)
            state = dict(line.split() for line in events)
            set_others(locked=state["populated"] == "1" and state["frozen"] == "0")
            # Not only on changes: systemd undoes the lock whenever it reloads.
            poll.poll(2000)


if sys.argv[1:] == ["unlock"]:
    set_others(locked=False)
else:
    try:
        main()
    except OSError:
        if ANDROID.exists():
            raise
