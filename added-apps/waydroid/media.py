"""Shows what plays in Android as a media player on the desktop (MPRIS).

It runs twice. As root it only starts, for as long as Android runs, DesktopMedia.java inside
Android and "media.py player" as the desktop user, and connects the two. The player is what
the desktop sees. It treats everything from Android as untrusted text and numbers.
"""
import base64
import binascii
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

ANDROID = Path(os.environ["ANDROID"])  # exists while Android runs


def bridge():
    command = json.loads(os.environ["HELPER_COMMAND"])
    user = {}
    if name := os.environ.get("DESKTOP_USER"):
        import pwd
        entry = pwd.getpwnam(name)
        user = {"user": entry.pw_uid, "group": entry.pw_gid, "extra_groups": []}
        os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{entry.pw_uid}"
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{entry.pw_uid}/bus"
    while ANDROID.exists():
        to_player, from_android = os.pipe()
        to_android, from_player = os.pipe()
        started = []
        try:
            started.append(subprocess.Popen([sys.executable, *PYTHON_OPTIONS, __file__, "player"],
                                            stdin=to_player, stdout=from_player, **user))
            started.append(subprocess.Popen(command, stdin=to_android, stdout=from_android))
        finally:
            for end in to_player, from_android, to_android, from_player:
                os.close(end)
        # Each ends with its pipe, so when either is gone the other follows.
        while all(process.poll() is None for process in started):
            time.sleep(1)
        for process in started:
            process.kill()
            process.wait()
        time.sleep(3)


PYTHON_OPTIONS = ["-I"]
ROOT = "org.mpris.MediaPlayer2"
PLAYER = ROOT + ".Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
# PlaybackState.ACTION_*
CAN = {"pause": 1 << 1 | 1 << 9, "play": 1 << 2 | 1 << 9, "previous": 1 << 4, "next": 1 << 5, "seek": 1 << 8}
LONGEST_LINE = 2_000_000


def text(value, longest=300):
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", " ",
                           value).split())[:longest] if isinstance(value, str) else ""


def number(value, highest=2**53):
    """In 0..highest, whatever Android sent."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0
    return max(0, min(value, highest))


def png(width, height, pixels):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + pixels[y * width * 3:(y + 1) * width * 3] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 3)) + chunk(b"IEND", b""))


def player():
    import dbus
    import dbus.mainloop.glib
    import dbus.service
    from gi.repository import GLib

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    loop = GLib.MainLoop()
    bus = dbus.SessionBus()
    covers = Path(os.environ["XDG_RUNTIME_DIR"]) / "waydroid-media"
    covers.mkdir(mode=0o700, exist_ok=True)

    def send(command):
        try:
            os.write(1, command.encode() + b"\n")
        except OSError:
            loop.quit()

    class Player(dbus.service.Object):
        def __init__(self):
            super().__init__()
            self.now = None  # what Android last reported; None: nothing to show
            self.since = 0.0
            self.track = 0
            self.cover = ""
            self.name = None

        # What Android says

        def report(self, line):
            try:
                now = json.loads(line)
            except (ValueError, RecursionError):
                return
            if not isinstance(now, dict) or not text(now.get("title")):
                self.show(None)
                return
            pixels = now.pop("pixels", None)
            if pixels is not None:
                self.cover = self.save(now.get("width"), now.get("height"), pixels)
            elif now.get("cover") is not True:
                self.cover = ""
            package = now.get("package")
            self.show({
                "package": package if isinstance(package, str) and re.fullmatch(r"[A-Za-z0-9_.]{1,200}", package) else "",
                "app": text(now.get("app"), 60) or "Android",
                "title": text(now.get("title")),
                "artist": text(now.get("artist")),
                "album": text(now.get("album")),
                "length": int(number(now.get("length"))),
                "playing": now.get("playing") is True,
                "position": number(now.get("position")),
                "speed": number(now.get("speed"), 10),
                "actions": int(number(now.get("actions"))),
                "cover": self.cover,
            })

        def save(self, width, height, pixels):
            for old in covers.iterdir():
                old.unlink()
            if not (type(width) is type(height) is int and 0 < width <= 512 and 0 < height <= 512):
                return ""
            try:
                pixels = base64.b64decode(pixels, validate=True)
            except (TypeError, ValueError, binascii.Error):
                return ""
            if len(pixels) != width * height * 3:
                return ""
            # A new name for each: the desktop keeps pictures by name.
            file = covers / f"{hashlib.sha256(pixels).hexdigest()[:24]}.png"
            file.write_bytes(png(width, height, pixels))
            return file.as_uri()

        def show(self, now):
            before, expected = self.now, self.position()
            if now and (not before or any(now[key] != before[key] for key in ("package", "title", "artist", "length"))):
                self.track += 1
            self.now, self.since = now, time.monotonic()
            if not now:
                self.hide()
                return
            if not self.name:
                self.name = dbus.service.BusName(ROOT + ".waydroid", bus, do_not_queue=True)
                self.add_to_connection(bus, "/org/mpris/MediaPlayer2")
            self.PropertiesChanged(ROOT, self.root(), [])
            changed = self.state()
            del changed["Position"]
            self.PropertiesChanged(PLAYER, changed, [])
            if before and abs(self.position() - expected) > 1500:
                self.Seeked(dbus.Int64(self.position() * 1000))

        def hide(self):
            if self.name:
                self.name = None
                self.remove_from_connection()
                bus.release_name(ROOT + ".waydroid")

        def position(self):
            if not self.now:
                return 0
            position = self.now["position"] + (time.monotonic() - self.since) * 1000 * self.now["speed"]
            return int(min(position, self.now["length"] or position))

        # What the desktop asks

        def root(self):
            app = self.now["package"]
            return dbus.Dictionary({
                "Identity": self.now["app"],
                "DesktopEntry": f"waydroid.{app}" if app else "Waydroid",
                "CanQuit": False, "CanRaise": False, "HasTrackList": False,
                "SupportedUriSchemes": dbus.Array([], "s"), "SupportedMimeTypes": dbus.Array([], "s"),
            }, "sv")

        def state(self):
            now = self.now
            data = dbus.Dictionary({
                "mpris:trackid": self.track_id(),
                "xesam:title": now["title"],
            }, "sv")
            if now["artist"]:
                data["xesam:artist"] = dbus.Array([now["artist"]], "s")
            if now["album"]:
                data["xesam:album"] = now["album"]
            if now["length"]:
                data["mpris:length"] = dbus.Int64(now["length"] * 1000)
            if now["cover"]:
                data["mpris:artUrl"] = now["cover"]
            can = {name: bool(now["actions"] & bits) for name, bits in CAN.items()}
            return dbus.Dictionary({
                "PlaybackStatus": "Playing" if now["playing"] else "Paused",
                "Metadata": data,
                "Position": dbus.Int64(self.position() * 1000),
                "Rate": 1.0, "MinimumRate": 1.0, "MaximumRate": 1.0,
                "CanControl": True, "CanPlay": can["play"], "CanPause": can["pause"],
                "CanGoNext": can["next"], "CanGoPrevious": can["previous"],
                "CanSeek": can["seek"] and bool(now["length"]),
            }, "sv")

        def track_id(self):
            return dbus.ObjectPath(f"/id/waydro/track/{self.track}")

        def seek(self, position):
            if self.now and self.now["length"]:
                send(f"seek {max(0, min(int(position), self.now['length']))}")

        @dbus.service.method(PLAYER)
        def Play(self): send("play")

        @dbus.service.method(PLAYER)
        def Pause(self): send("pause")

        @dbus.service.method(PLAYER)
        def PlayPause(self): send("pause" if self.now and self.now["playing"] else "play")

        @dbus.service.method(PLAYER)
        def Stop(self): send("stop")

        @dbus.service.method(PLAYER)
        def Next(self): send("next")

        @dbus.service.method(PLAYER)
        def Previous(self): send("previous")

        @dbus.service.method(PLAYER, "x")
        def Seek(self, offset): self.seek(self.position() + offset // 1000)

        @dbus.service.method(PLAYER, "ox")
        def SetPosition(self, track, position):
            if track == self.track_id():
                self.seek(position // 1000)

        @dbus.service.method(PLAYER, "s")
        def OpenUri(self, uri): pass

        @dbus.service.method(ROOT)
        def Raise(self): pass

        @dbus.service.method(ROOT)
        def Quit(self): pass

        @dbus.service.method(PROPERTIES, "ss", "v")
        def Get(self, interface, name):
            return self.GetAll(interface)[name]

        @dbus.service.method(PROPERTIES, "s", "a{sv}")
        def GetAll(self, interface):
            return {ROOT: self.root, PLAYER: self.state}[interface]()

        @dbus.service.method(PROPERTIES, "ssv")
        def Set(self, interface, name, value): pass

        @dbus.service.signal(PROPERTIES, "sa{sv}as")
        def PropertiesChanged(self, interface, changed, invalidated): pass

        @dbus.service.signal(PLAYER, "x")
        def Seeked(self, position): pass

    shown = Player()
    received = bytearray()
    paused = False

    def read(source, condition):
        data = os.read(0, 1 << 20)
        received.extend(data)
        if not data or len(received) > LONGEST_LINE:
            loop.quit()
            return False
        *lines, rest = received.split(b"\n")
        received[:] = rest
        for line in lines:
            shown.report(line)
        return True

    # pause.py stops Android's processes when its last window closes: nothing plays then,
    # and Android cannot say so.
    def check_paused():
        nonlocal paused
        try:
            now = "frozen 1" in (ANDROID / "cgroup.events").read_text()
        except OSError:
            loop.quit()
            return False
        if now and not paused:
            shown.hide()
        elif paused and not now:
            send("report")
        paused = now
        return True

    GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, read)
    GLib.timeout_add(1000, check_paused)
    loop.run()
    shown.hide()


if sys.argv[1:] == ["player"]:
    player()
else:
    bridge()
