"""Denying a game's updates by making Steam believe its install is current.

Steam decides a game needs an update by comparing the build and depot manifests
recorded in steamapps/appmanifest_<appid>.acf with the newest ones it knows for
the installed branch, which it caches in appcache/appinfo.vdf. Writing those
newest values into the manifest (with the game's files untouched) makes Steam
show the game as up to date and launch it as it is. The real values are saved
first, so allowing updates again puts them back and Steam then updates normally.

Steam only reads manifests when it starts, so every change here needs Steam
closed. When Steam later learns of a newer build, `sync` writes that one too.
"""

import fcntl
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import steam
from .vdf import AppInfo

# Top-level AppState keys rewritten while updates are denied. Their original
# values are saved, so allowing updates restores the manifest exactly.
FAKE_KEYS = {
    "StateFlags": str(steam.FULLY_INSTALLED),
    "ScheduledAutoUpdate": "0",
    "UpdateResult": "0",
    "BytesToDownload": "0",
    "BytesDownloaded": "0",
    "BytesToStage": "0",
    "BytesStaged": "0",
    # "Only update this game when I launch it": should Steam learn of a newer
    # build mid-session, it does not start downloading it in the background.
    "AutoUpdateBehavior": "1",
}


class UpdateError(Exception):
    pass


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(Path.home(), ".local/state")
    return Path(base) / "steam-updates"


@contextmanager
def locked_state():
    """Load the deny list under an exclusive lock, and save it on success."""
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(directory / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory / "state.json"
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            data = {}
        data.setdefault("version", 1)
        data.setdefault("denied", {})
        before = json.dumps(data, sort_keys=True)
        yield data
        if json.dumps(data, sort_keys=True) != before:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
            os.replace(tmp, path)


def read_state():
    try:
        data = json.loads((state_dir() / "state.json").read_text())
    except FileNotFoundError:
        data = {}
    data.setdefault("denied", {})
    return data


# ── What Steam considers the newest build ────────────────────


@dataclass
class Latest:
    buildid: str
    depots: dict  # depot id -> (manifest gid, size)


def _manifest(depot, branch):
    entry = depot.get("manifests", {}).get(branch)
    if isinstance(entry, dict) and entry.get("gid"):
        return str(entry["gid"]), str(entry.get("size", ""))
    if isinstance(entry, str) and entry:
        return entry, ""
    return None


def latest_build(appinfo, game):
    try:
        app = appinfo.get(game.appid)
    except ValueError as error:
        raise UpdateError(f"Could not read Steam's cache for this app: {error}") from error
    if app is None:
        raise UpdateError("Steam has not cached this app's details yet; start Steam once.")
    depots = app.get("depots", {})
    branch = game.branch
    info = depots.get("branches", {}).get(branch)
    if not info or "buildid" not in info:
        raise UpdateError(f"Steam's cache has no build for the '{branch}' branch.")

    result = {}
    for depot_id in game.depots:
        depot = depots.get(depot_id)
        if isinstance(depot, dict) and "depotfromapp" in depot and "manifests" not in depot:
            other = appinfo.get(depot["depotfromapp"]) or {}
            depot = other.get("depots", {}).get(depot_id)
        found = _manifest(depot, branch) if isinstance(depot, dict) else None
        if found is None:
            if isinstance(depot, dict) and branch in depot.get("encryptedmanifests", {}):
                raise UpdateError(f"The '{branch}' branch has encrypted manifests; switch to public.")
            raise UpdateError(f"No manifest for depot {depot_id} on the '{branch}' branch.")
        result[depot_id] = found
    return Latest(str(info["buildid"]), result)


def is_current(game, latest):
    """Whether the manifest already names the newest build and depot manifests."""
    if game.buildid != latest.buildid:
        return False
    return all(
        game.depots.get(depot_id, {}).get("manifest") == gid
        for depot_id, (gid, _) in latest.depots.items()
    )


# ── Rewriting manifests ──────────────────────────────────────


def _real_state(game):
    keys = {key: game.state[key] for key in (*FAKE_KEYS, "buildid", "TargetBuildID") if key in game.state}
    depots = {
        depot_id: {k: v for k, v in depot.items() if k in ("manifest", "size")}
        for depot_id, depot in game.depots.items()
        if isinstance(depot, dict)
    }
    mode = game.manifest.stat().st_mode & 0o777
    return {"keys": keys, "depots": depots, "mode": mode}


def _check_rewritable(game):
    flags = game.state_flags
    if not flags & steam.FULLY_INSTALLED or flags & ~steam.REWRITABLE_STATES:
        raise UpdateError(
            f"Steam is busy with {game.name} (state {flags}); let it finish first."
        )


def _write_fake(game, latest):
    data = steam.read_manifest(game.manifest)
    app = data["AppState"]
    for key, value in FAKE_KEYS.items():
        if key in app:
            app[key] = value
    app["buildid"] = latest.buildid
    if "TargetBuildID" in app:
        app["TargetBuildID"] = latest.buildid
    for depot_id, (gid, size) in latest.depots.items():
        depot = app.setdefault("InstalledDepots", {}).setdefault(depot_id, {})
        depot["manifest"] = gid
        if size and "size" in depot:
            depot["size"] = size
    steam.write_manifest(game.manifest, data, 0o444)


def _require_closed():
    if steam.steam_running():
        raise UpdateError("Steam is running. Close it first; it rewrites manifests on exit.")


def deny(game, appinfo, entries):
    _require_closed()
    entry = entries.get(game.appid)
    if entry is None:
        _check_rewritable(game)
        entry = {"name": game.name, "real": _real_state(game), "denied_at": int(time.time())}
    latest = latest_build(appinfo, game)
    _write_fake(game, latest)
    entry["fake_buildid"] = latest.buildid
    entries[game.appid] = entry


def allow(game, entries):
    _require_closed()
    entry = entries.get(game.appid)
    if entry is None:
        if game.manifest.stat().st_mode & 0o222:
            return  # never denied
        # Read-only without a saved state: the deny list was lost. The manifest
        # still claims the newest build, so only a file check can find the real one.
        os.chmod(game.manifest, 0o755)
        raise UpdateError(
            "Its saved install state is missing, so the real build is unknown. The manifest "
            "is writable again; use Properties → Installed Files → Verify integrity in Steam."
        )
    data = steam.read_manifest(game.manifest)
    app = data["AppState"]
    real = entry["real"]
    for key, value in real["keys"].items():
        app[key] = value
    installed = app.setdefault("InstalledDepots", {})
    for depot_id, values in real["depots"].items():
        installed.setdefault(depot_id, {}).update(values)
    steam.write_manifest(game.manifest, data, real.get("mode", 0o644))
    del entries[game.appid]


def sync(root, entries, log=print):
    """Bring every denied game's manifest up to the newest build Steam knows.

    Also notices when Steam really updated a denied game (a verify, or Update
    pressed in Steam): the new build is then what is installed, so it becomes
    the state that allowing updates restores.
    """
    _require_closed()
    if not entries:
        return []
    games = steam.installed_games(root)
    appinfo = AppInfo(steam.appinfo_path(root))
    changed = []
    for appid, entry in entries.items():
        game = games.get(appid)
        if game is None:
            continue  # uninstalled, or its library is not mounted
        updated_for_real = (
            game.buildid != entry.get("fake_buildid")
            and game.state_flags == steam.FULLY_INSTALLED
        )
        try:
            _check_rewritable(game)
            if updated_for_real:
                entry["real"] = _real_state(game)
                log(f"{game.name}: Steam installed build {game.buildid}; keeping it.")
            latest = latest_build(appinfo, game)
        except UpdateError as error:
            log(f"{game.name}: {error}")
            continue
        manifest_mode = game.manifest.stat().st_mode & 0o777
        if is_current(game, latest) and game.state_flags == steam.FULLY_INSTALLED and manifest_mode == 0o444:
            continue
        _write_fake(game, latest)
        entry["fake_buildid"] = latest.buildid
        changed.append(game.name)
        log(f"{game.name}: hid the update to build {latest.buildid}.")
    return changed


def stale_denied(root, entries):
    """Denied games for which Steam knows a newer build than the one written.
    While Steam runs these show as needing an update until it restarts."""
    games = steam.installed_games(root)
    appinfo = AppInfo(steam.appinfo_path(root))
    stale = []
    for appid, entry in entries.items():
        game = games.get(appid)
        if game is None:
            continue
        try:
            latest = latest_build(appinfo, game)
        except UpdateError:
            continue
        if latest.buildid != entry.get("fake_buildid"):
            stale.append((game, latest.buildid))
    return stale
