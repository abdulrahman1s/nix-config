"""Finding Steam, its libraries, installed games, and whether it is running."""

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import vdf

# StateFlags bits Steam writes into appmanifest_*.acf.
UPDATE_REQUIRED = 2
FULLY_INSTALLED = 4
UPDATE_PAUSED = 512
UPDATE_STARTED = 1024
# States a game may be in for its update state to be rewritten: installed, with an
# update known, queued, or paused. Anything else (running, validating, moving,
# downloading right now) is left alone.
REWRITABLE_STATES = UPDATE_REQUIRED | FULLY_INSTALLED | UPDATE_PAUSED | UPDATE_STARTED

# Tools, runtimes, and redistributables are hidden from the list by default.
GAME_TYPES = {"game", "demo", "application", "mod", "beta"}


def steam_root():
    home = Path.home()
    for candidate in (
        home / ".local/share/Steam",
        home / ".steam/steam",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    ):
        if (candidate / "steamapps/libraryfolders.vdf").is_file():
            return candidate.resolve()
    raise FileNotFoundError("No Steam installation found (no steamapps/libraryfolders.vdf)")


def library_paths(root):
    """Every library Steam knows about that is currently mounted."""
    paths = [Path(root)]
    data = vdf.loads((Path(root) / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8"))
    for entry in data.get("libraryfolders", {}).values():
        if isinstance(entry, dict) and entry.get("path"):
            paths.append(Path(entry["path"]))
    seen, mounted = set(), []
    for path in paths:
        try:
            key = path.resolve()
        except OSError:
            continue
        if key in seen or not (path / "steamapps").is_dir():
            continue
        seen.add(key)
        mounted.append(path)
    return mounted


@dataclass
class Game:
    appid: str
    name: str
    manifest: Path
    library: Path
    state: dict  # the parsed AppState section

    @property
    def state_flags(self):
        try:
            return int(self.state.get("StateFlags", "0"))
        except ValueError:
            return 0

    @property
    def buildid(self):
        return self.state.get("buildid", "")

    @property
    def branch(self):
        for section in ("MountedConfig", "UserConfig"):
            key = self.state.get(section, {}).get("BetaKey")
            if key:
                return key
        return "public"

    @property
    def depots(self):
        return self.state.get("InstalledDepots", {})


def read_manifest(path):
    data = vdf.loads(Path(path).read_text(encoding="utf-8"))
    if "AppState" not in data:
        raise ValueError(f"{path} has no AppState section")
    return data


def installed_games(root):
    games = {}
    for library in library_paths(root):
        for manifest in sorted((library / "steamapps").glob("appmanifest_*.acf")):
            try:
                state = read_manifest(manifest)["AppState"]
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            appid = state.get("appid") or manifest.stem.split("_", 1)[1]
            games.setdefault(appid, Game(appid, state.get("name", appid), manifest, library, state))
    return games


def write_manifest(path, data, mode):
    """Replace a manifest atomically with the given file mode. Denied games get a
    read-only file, which keeps Steam from writing its own update state back."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.steam-updates.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(vdf.dumps(data))
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def appinfo_path(root):
    return Path(root) / "appcache/appinfo.vdf"


# ── The Steam client ─────────────────────────────────────────


def steam_pids():
    """This user's Steam client processes: the client and web helper by name, and
    anything run from the client's own directories. The runtime's helpers there
    (srt-logger, the pressure-vessel loader) outlive the `steam` process by a few
    seconds while Steam is still shutting down. Proton under compatibilitytools.d
    is left out: launchers such as umu can run it with Steam closed."""
    try:
        root = steam_root()
        prefixes = tuple(f"{root}/{name}/" for name in ("steamrt64", "ubuntu12_32", "ubuntu12_64"))
    except FileNotFoundError:
        prefixes = ()
    uid = os.getuid()
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != uid:
                continue
            with open(f"/proc/{entry}/comm", encoding="utf-8", errors="replace") as f:
                comm = f.read().strip()
            if comm in ("steam", "steamwebhelper"):
                pids.append(int(entry))
            elif prefixes and os.readlink(f"/proc/{entry}/exe").startswith(prefixes):
                pids.append(int(entry))
        except OSError:
            continue
    return pids


def steam_running():
    return bool(steam_pids())


def shutdown_steam(timeout=90, settle=3):
    """Ask Steam to exit and wait until it has stayed gone for `settle` seconds.
    Steam writes manifests while it shuts down, and a Steam started before the
    old one is fully gone just hands over to it and exits."""
    if not steam_running():
        return True
    subprocess.run(["steam", "-shutdown"], stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=False, timeout=60)
    deadline = time.monotonic() + timeout
    gone_since = None
    while time.monotonic() < deadline:
        if steam_running():
            gone_since = None
        elif gone_since is None:
            gone_since = time.monotonic()
        elif time.monotonic() - gone_since >= settle:
            return True
        time.sleep(0.5)
    return False


def start_steam():
    """Start Steam detached from this terminal, the way the desktop would."""
    if os.environ.get("NIRI_SOCKET"):
        command = ["niri", "msg", "action", "spawn", "--", "steam"]
    else:
        command = ["systemd-run", "--user", "--collect", "--quiet", "--slice=app.slice",
                   f"--unit=app-steam-updates-steam-{os.getpid()}", "--", "steam"]
    subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
