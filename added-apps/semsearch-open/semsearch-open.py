#!@python3@/bin/python3
"""semsearch-open: open a search result where it matched.

    semsearch-open [--page N | --time SECONDS | --line N | --reveal] [--dry-run] FILE

A PDF opens at its page, a recording or video at its moment and source code at
its line when the application that handles the file is known to support that;
otherwise the file opens as usual. --reveal selects it in the file manager.
"""

import argparse
import os
import pathlib
import shutil
import subprocess
import sys

XDG_MIME = "@xdgUtils@/bin/xdg-mime"
XDG_OPEN = "@xdgUtils@/bin/xdg-open"
GIO = "@glib@/bin/gio"
DBUS_SEND = "@dbus@/bin/dbus-send"
# The editor for --line, with {file} and {line} filled in.
EDITOR = @editorCommand@

# Desktop entries whose application takes "#page=N" on a file URL.
BROWSERS = ("brave", "chrom", "firefox", "librewolf", "vivaldi", "zen", "edge", "opera")
# PDF viewers that take a page on the command line: part of the desktop id → arguments before the file.
PDF_VIEWERS = {
    "evince": lambda page: ["evince", f"--page-index={page}"],
    "papers": lambda page: ["papers", f"--page-index={page}"],
    "atril": lambda page: ["atril", f"--page-index={page}"],
    "xreader": lambda page: ["xreader", f"--page-index={page}"],
    "okular": lambda page: ["okular", "--page", str(page)],
    "zathura": lambda page: ["zathura", f"--page={page}"],
    "sioyek": lambda page: ["sioyek", "--page", str(page)],
}
# Players that take a start position: part of the desktop id → arguments before the file.
PLAYERS = {
    "mpv": lambda seconds: ["mpv", f"--start={seconds}"],
    "vlc": lambda seconds: ["vlc", f"--start-time={seconds}"],
    "celluloid": lambda seconds: ["celluloid", f"--mpv-start={seconds}"],
}


def output(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


DRY_RUN = False


def start(command: list[str]) -> bool:
    """Starts a program on its own; False when it is not installed."""
    if shutil.which(command[0]) is None:
        return False
    if DRY_RUN:
        print(" ".join(command))
        return True
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return True


def handler(path: str) -> str:
    """The desktop id of the default application for a file ("org.gnome.Evince.desktop"), or ""."""
    kind = output(XDG_MIME, "query", "filetype", path)
    return output(XDG_MIME, "query", "default", kind) if kind else ""


def desktop_file(desktop_id: str) -> str | None:
    folders = [os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")]
    folders += (os.environ.get("XDG_DATA_DIRS") or "/run/current-system/sw/share").split(":")
    for folder in folders:
        candidate = os.path.join(folder, "applications", desktop_id)
        if os.path.isfile(candidate):
            return candidate
    return None


def open_plain(path: str) -> None:
    start([XDG_OPEN, path])


def open_page(path: str, page: int) -> None:
    desktop_id = handler(path)
    lower = desktop_id.lower()
    for name, arguments in PDF_VIEWERS.items():
        if name in lower and start([*arguments(page), path]):
            return
    if any(name in lower for name in BROWSERS):
        entry = desktop_file(desktop_id)
        if entry and start([GIO, "launch", entry, f"{pathlib.Path(path).as_uri()}#page={page}"]):
            return
    open_plain(path)


def open_time(path: str, seconds: int) -> None:
    lower = handler(path).lower()
    for name, arguments in PLAYERS.items():
        if name in lower and start([*arguments(seconds), path]):
            return
    # The default application cannot seek from the command line: prefer a player that can.
    for name, arguments in PLAYERS.items():
        if start([*arguments(seconds), path]):
            return
    open_plain(path)


def open_line(path: str, line: int) -> None:
    command = [part.replace("{file}", path).replace("{line}", str(line)) for part in EDITOR]
    if not command or not start(command):
        open_plain(path)


def reveal(path: str) -> None:
    command = [DBUS_SEND, "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
               "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
               f"array:string:{pathlib.Path(path).as_uri()}", "string:"]
    if DRY_RUN:
        print(" ".join(command))
        return
    shown = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if shown.returncode != 0:
        open_plain(os.path.dirname(path))


def main() -> int:
    parser = argparse.ArgumentParser(prog="semsearch-open", description=__doc__.split("\n\n")[0])
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--page", type=int)
    where.add_argument("--time", type=int, metavar="SECONDS")
    where.add_argument("--line", type=int)
    where.add_argument("--reveal", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="print the command instead of running it")
    parser.add_argument("file")
    options = parser.parse_args()
    global DRY_RUN
    DRY_RUN = options.dry_run
    path = os.path.abspath(options.file)
    if not os.path.exists(path):
        print(f"semsearch-open: no such file: {path}", file=sys.stderr)
        return 1
    if options.reveal:
        reveal(path)
    elif options.page is not None:
        open_page(path, options.page)
    elif options.time is not None:
        open_time(path, options.time)
    elif options.line is not None:
        open_line(path, options.line)
    else:
        open_plain(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
