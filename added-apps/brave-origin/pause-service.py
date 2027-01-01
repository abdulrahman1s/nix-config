"""Pauses Brave for pause-watch.py, which runs in the session.

Brave has its own user, so only root can. A connection says one word:
  pause    paused for as long as the connection stays open
  resume   wake up and stay awake for a while: Brave is about to be used
Whatever goes wrong ends in a Brave that runs.
"""
import os
import re
import select
import signal
import socket
import sys
import time
from pathlib import Path

# Written directly: systemd refuses to stop a unit that `systemctl freeze` has
# paused, and a shutdown then takes minutes and loses the session.
GROUPS = Path("/sys/fs/cgroup/sandboxed.slice")
AWAKE = 10  # seconds after `resume`
# Paused for hours, it would never read what the compositor and the session bus
# send it, and could lose both. So it gets a moment now and then.
REST = float(os.environ.get("PAUSE_REST", 600))
MOMENT = 2


def groups():
    return list(GROUPS.glob("sandboxed-brave@*.service"))


def write(group, value):
    try:
        (group / "cgroup.freeze").write_text(value)
    except OSError:
        if group.exists():
            raise


def should_end(group):
    """A paused Brave cannot notice that its session is gone, or that it was
    asked to stop."""
    # <n>-<cookie>-<process of the session side>_<id>-<uid>
    client = re.match(r".*@\d+-\d+-(\d+)", group.name)
    if client and not os.path.exists(f"/proc/{client[1]}"):
        return True
    try:
        for pid in (group / "cgroup.procs").read_text().split():
            status = Path(f"/proc/{pid}/status").read_text()
            pending = re.search(r"^ShdPnd:\s*(\w+)", status, re.MULTILINE)
            if pending and int(pending[1], 16) >> (signal.SIGTERM - 1) & 1:
                return True
    except OSError:
        return True
    return False


class Pause:
    def __init__(self):
        self.holder = None
        self.paused = False
        self.groups = []
        self.awake_until = 0
        self.change_at = 0
        self.thaw()  # left over from a service that was killed

    def freeze(self):
        self.groups = groups()
        if not self.groups:
            return False
        self.paused = True
        self.change_at = time.monotonic() + REST
        for group in self.groups:
            write(group, "1")
        return True

    def thaw(self):
        for group in groups():
            write(group, "0")
        self.paused = False

    def release(self):
        if self.paused:
            self.thaw()
        if self.holder:
            self.holder.close()
            self.holder = None

    def handle(self, connection):
        connection.settimeout(1)
        word = connection.recv(16).strip()
        if word == b"resume":
            self.awake_until = time.monotonic() + AWAKE
            self.release()
            connection.sendall(b"ok\n")
        elif word == b"pause" and time.monotonic() >= self.awake_until:
            self.release()
            if self.freeze():
                self.holder = connection
                connection.sendall(b"ok\n")
                return
        connection.close()

    def step(self, listener):
        waiting = [listener] + ([self.holder] if self.holder else [])
        ready = select.select(waiting, [], [], 2 if self.holder else None)[0]
        if self.holder in ready:
            self.release()
        if listener in ready:
            connection = listener.accept()[0]
            try:
                self.handle(connection)
            except OSError:
                connection.close()
                if self.holder is connection:
                    self.release()
        if not self.holder:
            return
        if self.paused and any(should_end(group) for group in self.groups):
            self.release()
        elif time.monotonic() >= self.change_at:
            if self.paused:
                self.thaw()
                self.change_at = time.monotonic() + MOMENT
            elif not self.freeze():
                self.release()


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    pause = Pause()
    listener = socket.socket(fileno=os.dup(0))
    try:
        while True:
            pause.step(listener)
    finally:
        pause.release()


main()
