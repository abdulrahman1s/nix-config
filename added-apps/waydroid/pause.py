"""Pauses Android as soon as it has no window, and stops it after a while.

Closing its window only hides Android, which keeps running. Paused, it uses no
processor time but keeps its memory. Opening an app wakes it (Waydroid does that).
"""
import json
import os
import select
import socket
import subprocess
import time

# In seconds:
QUIET = float(os.environ["QUIET"])  # paused, until it is stopped
OPENING = 60  # an app may take this long to show its window
SWITCH = 1  # one window may close just before the next one opens
SAVING = 10
STOP = ["systemctl", "--user", "stop", "--no-block", "waydroid-session.service"]


def is_android(window):
    # "Waydroid" is the whole Android screen, "waydroid.<package>" a single app.
    return (window.get("app_id") or "").lower().split(".")[0] == "waydroid"


class Windows:
    def __init__(self):
        self.niri = socket.socket(socket.AF_UNIX)
        self.niri.connect(os.environ["NIRI_SOCKET"])
        self.niri.sendall(b'"EventStream"\n')
        self.unread = b""
        self.open = None  # not known yet

    def read(self):
        data = self.niri.recv(65536)
        if not data:
            raise SystemExit("niri has closed the connection")
        *lines, self.unread = (self.unread + data).split(b"\n")
        for line in lines:
            self.apply(json.loads(line))

    def apply(self, event):
        if "WindowsChanged" in event:
            self.open = {w["id"] for w in event["WindowsChanged"]["windows"] if is_android(w)}
        elif self.open is None:
            return
        elif "WindowOpenedOrChanged" in event:
            window = event["WindowOpenedOrChanged"]["window"]
            (self.open.add if is_android(window) else self.open.discard)(window["id"])
        elif "WindowClosed" in event:
            self.open.discard(event["WindowClosed"]["id"])


def android(call):
    # Not when Android's root service is gone: asking would start it.
    subprocess.run(["busctl", "--system", "--auto-start=no", "--timeout=15", "call", "id.waydro.Container",
                    "/ContainerManager", "id.waydro.ContainerManager", call], check=True)


def main():
    windows = Windows()
    # Opening an app starts this program anew, some time before there is a window.
    state, until = "opening", time.monotonic() + OPENING
    while True:
        wait = max(0, until - time.monotonic()) if until is not None else None
        if select.select([windows.niri], [], [], wait)[0]:
            windows.read()
            if windows.open:
                if state in ("paused", "saving"):
                    android("Unfreeze")
                state, until = "open", None
            elif state == "open":
                state, until = "closed", time.monotonic() + SWITCH
            continue

        if state in ("opening", "closed"):
            android("Freeze")
            state, until = "paused", time.monotonic() + QUIET
        elif state == "paused":
            # Stopping kills Android. Let it write what the pause has held back.
            android("Unfreeze")
            state, until = "saving", time.monotonic() + SAVING
        elif state == "saving":
            print("no Android window for a while: stopping Android", flush=True)
            subprocess.run(STOP, check=True)
            return


main()
