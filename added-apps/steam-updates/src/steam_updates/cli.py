"""steam-updates: choose which Steam games may update.

Without a command it opens the interactive list. Games whose updates are
denied appear up to date in Steam and launch as installed.
"""

import argparse
import shutil
import subprocess
import sys
import time

from . import steam, updates, view
from .vdf import AppInfo


def resolve(names, games):
    chosen = []
    for name in names:
        if name in games:
            chosen.append(games[name])
            continue
        matches = [g for g in games.values() if name.casefold() in g.name.casefold()]
        exact = [g for g in matches if g.name.casefold() == name.casefold()]
        if len(exact) == 1 or len(matches) == 1:
            chosen.append((exact or matches)[0])
        elif not matches:
            raise SystemExit(f"steam-updates: no installed game matches '{name}'")
        else:
            options = ", ".join(f"{g.name} ({g.appid})" for g in matches[:8])
            raise SystemExit(f"steam-updates: '{name}' matches several games: {options}")
    return chosen


def apply_changes(root, deny=(), allow=(), restart_steam=False, log=print):
    """Apply deny/allow changes, closing Steam around them when asked to."""
    was_running = steam.steam_running()
    if was_running:
        if not restart_steam:
            raise updates.UpdateError(
                "Steam is running. Close it, or pass --restart-steam to close and reopen it.")
        log("Closing Steam…")
        if not steam.shutdown_steam():
            raise updates.UpdateError("Steam did not exit within 90 seconds.")
    failures = []
    try:
        # Steam rewrites manifests as it exits, so read them only now.
        games = steam.installed_games(root)
        deny = [games[g.appid] for g in deny if g.appid in games]
        allow = [games[g.appid] for g in allow if g.appid in games]
        appinfo = AppInfo(steam.appinfo_path(root))
        with updates.locked_state() as data:
            entries = data["denied"]
            for game in deny:
                try:
                    updates.deny(game, appinfo, entries)
                    log(f"{game.name}: updates denied.")
                except updates.UpdateError as error:
                    failures.append(f"{game.name}: {error}")
            for game in allow:
                try:
                    updates.allow(game, entries)
                    log(f"{game.name}: updates allowed.")
                except updates.UpdateError as error:
                    failures.append(f"{game.name}: {error}")
            updates.sync(root, entries, log=log)
    finally:
        if was_running:
            log("Starting Steam…")
            steam.start_steam()
    return failures


def cmd_list(args):
    for row in view.rows():
        if not (row.is_game or args.all):
            continue
        mark = "deny " if row.denied else "allow"
        print(f"{mark}  {row.game.appid:>8}  {row.game.name}  [{row.status}]")


def cmd_change(args, deny):
    root = steam.steam_root()
    games = resolve(args.games, steam.installed_games(root))
    try:
        failures = apply_changes(root, deny=games if deny else (), allow=() if deny else games,
                                 restart_steam=args.restart_steam)
    except updates.UpdateError as error:
        raise SystemExit(f"steam-updates: {error}") from error
    for failure in failures:
        print(f"steam-updates: {failure}", file=sys.stderr)
    return 1 if failures else 0


def cmd_sync(_args):
    root = steam.steam_root()
    try:
        with updates.locked_state() as data:
            updates.sync(root, data["denied"])
    except updates.UpdateError as error:
        raise SystemExit(f"steam-updates: {error}") from error


def notify(title, body):
    print(f"{title}: {body}", flush=True)
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "--app-name=Steam updates", "--icon=steam", title, body],
                       check=False)


def cmd_watch(args):
    """Keep denied games hidden: rewrite their manifests whenever Steam is closed
    and has learned of a newer build, and warn when that happens mid-session."""
    root, was_running, last_mtime, warned = None, None, None, set()
    while True:
        try:
            root = root or steam.steam_root()
            running = steam.steam_running()
            try:
                mtime = steam.appinfo_path(root).stat().st_mtime_ns
            except OSError:
                mtime = None
            if not running and (was_running is not False or mtime != last_mtime):
                with updates.locked_state() as data:
                    updates.sync(root, data["denied"], log=lambda m: print(m, flush=True))
            elif running and mtime != last_mtime:
                for game, build in updates.stale_denied(root, updates.read_state()["denied"]):
                    if (game.appid, build) in warned:
                        continue
                    warned.add((game.appid, build))
                    notify(f"{game.name} has a new update",
                           "Its updates are denied. Restart Steam to hide it; "
                           "until then Steam may update it when you press Play.")
            was_running, last_mtime = running, mtime
        except (OSError, ValueError, updates.UpdateError) as error:
            print(f"steam-updates: {error}", file=sys.stderr, flush=True)
        time.sleep(args.interval)


def main():
    parser = argparse.ArgumentParser(prog="steam-updates", description=__doc__.strip().splitlines()[0])
    sub = parser.add_subparsers(dest="command")
    p = sub.add_parser("list", help="print installed games and their update setting")
    p.add_argument("--all", action="store_true", help="include tools, runtimes, and redistributables")
    for name, help_text in (("deny", "hide updates for games"), ("allow", "let games update again")):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("games", nargs="+", help="app ID or (part of) a name")
        p.add_argument("--restart-steam", action="store_true",
                       help="close Steam first if it is running, then start it again")
    sub.add_parser("sync", help="hide newer builds of denied games (Steam must be closed)")
    p = sub.add_parser("watch", help="keep denied games hidden (run by the user service)")
    p.add_argument("--interval", type=float, default=5)
    args = parser.parse_args()

    if args.command is None:
        from .tui import run
        return run()
    if args.command == "list":
        return cmd_list(args)
    if args.command in ("deny", "allow"):
        return cmd_change(args, deny=args.command == "deny")
    if args.command == "sync":
        return cmd_sync(args)
    if args.command == "watch":
        return cmd_watch(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
