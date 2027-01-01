"""Asks pause-service.py to pause Brave while it has no window.

Not while it still loads something, such as a download that goes on after its
window was closed.
"""
import json
import os
import select
import socket
import subprocess
import time

QUIET = float(os.environ.get("PAUSE_QUIET", 15))  # seconds without a window
TRAFFIC = 20_000  # bytes a second, in either direction
SERVICE = "/run/brave-pause.sock"


def is_brave(window):
    return "brave" in (window.get("app_id") or "").lower()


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
            self.open = {w["id"] for w in event["WindowsChanged"]["windows"] if is_brave(w)}
        elif self.open is None:
            return
        elif "WindowOpenedOrChanged" in event:
            window = event["WindowOpenedOrChanged"]["window"]
            (self.open.add if is_brave(window) else self.open.discard)(window["id"])
        elif "WindowClosed" in event:
            self.open.discard(event["WindowClosed"]["id"])


def traffic():
    shown = subprocess.run(
        ["systemctl", "show", "sandboxed-brave@*", "--property=IPIngressBytes,IPEgressBytes"],
        capture_output=True, text=True, timeout=10).stdout
    counts = [line.partition("=")[2] for line in shown.splitlines()]
    return sum(int(count) for count in counts if count.isdigit())


def pause():
    """A connection that keeps Brave paused, or None."""
    connection = socket.socket(socket.AF_UNIX)
    connection.settimeout(15)
    try:
        connection.connect(SERVICE)
        connection.sendall(b"pause\n")
        if connection.recv(16) == b"ok\n":
            return connection
    except OSError:
        pass
    connection.close()
    return None


def main():
    windows, paused = Windows(), None
    since = before = None  # when the last window closed, and the traffic then
    while True:
        wait = max(0, since + QUIET - time.monotonic()) if since is not None and not paused else None
        ready = select.select([windows.niri] + ([paused] if paused else []), [], [], wait)[0]
        if windows.niri in ready:
            windows.read()
        if paused and (paused in ready or windows.open):
            # Brave was started, or the service has ended.
            paused.close()
            paused = since = None
        if windows.open or windows.open is None:
            since = None
        elif since is None:
            since, before = time.monotonic(), traffic()
        elif not paused and time.monotonic() >= since + QUIET:
            now = traffic()
            if now - before < TRAFFIC * QUIET:
                paused = pause()
            since, before = time.monotonic(), now


main()
