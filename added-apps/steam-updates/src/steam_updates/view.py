"""The game list as both the CLI and the TUI show it."""

from dataclasses import dataclass

from . import steam, updates
from .vdf import AppInfo


@dataclass
class Row:
    game: steam.Game
    denied: bool
    status: str
    latest: str  # newest build Steam knows, or "" when unknown
    is_game: bool


def describe(game, appinfo, entry, running):
    try:
        latest = updates.latest_build(appinfo, game) if appinfo else None
        problem = None
    except updates.UpdateError as error:
        latest, problem = None, str(error)

    if entry is not None:
        real = entry["real"]
        real_build = real["keys"].get("buildid", "")
        if latest is None:
            status = "Denied"
        elif latest.buildid != entry.get("fake_buildid"):
            status = ("Denied · new update, restart Steam to hide it" if running
                      else "Denied · new update, hidden on next sync")
        elif (
            real_build != latest.buildid
            or int(real["keys"].get("StateFlags", "0") or 0) & steam.UPDATE_REQUIRED
            or any(real["depots"].get(depot_id, {}).get("manifest") != gid
                   for depot_id, (gid, _) in latest.depots.items())
        ):
            status = f"Update hidden (installed {real_build})"
        else:
            status = "Denied · up to date"
    elif problem:
        status = problem
    elif latest is None:
        status = "Unknown (Steam's app cache is unreadable)"
    elif game.state_flags & steam.UPDATE_REQUIRED or not updates.is_current(game, latest):
        status = "Update available"
    else:
        status = "Up to date"
    return status, latest.buildid if latest else ""


def rows(root=None):
    root = root or steam.steam_root()
    try:
        appinfo = AppInfo(steam.appinfo_path(root))
    except (OSError, ValueError):
        appinfo = None
    entries = updates.read_state()["denied"]
    running = steam.steam_running()
    result = []
    for game in steam.installed_games(root).values():
        entry = entries.get(game.appid)
        status, latest = describe(game, appinfo, entry, running)
        app = appinfo.get(game.appid) if appinfo and game.appid in appinfo else None
        kind = str((app or {}).get("common", {}).get("type", "game")).lower()
        result.append(Row(game, entry is not None, status, latest, kind in steam.GAME_TYPES))
    result.sort(key=lambda row: row.game.name.casefold())
    return result
