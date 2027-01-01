"""Shows the desktop the covers of what Brave plays (covers.nix).

Brave announces a cover as a file in its temporary folder, which only Brave can
read and which also holds the socket that controls it. So the pictures, and
nothing else, are copied to a folder that has the same path outside.

  covers.py <temporary folder of Brave> <folder for the copies>
"""
import ctypes
import os
import re
import stat
import struct
import sys

NAME = re.compile(r"\.(org|com)\.[\w.]+\.\w{6}")  # Chromium's temporary files
PICTURE = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")
LARGEST = 8 << 20
CLOSE_WRITE, MOVED_FROM, MOVED_TO, DELETE, OVERFLOW = 0x8, 0x40, 0x80, 0x200, 0x4000


def picture(path):
    """Its content, if it is one."""
    try:
        file = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None  # gone again, or a link
    with open(file, "rb") as opened:
        about = os.fstat(file)
        if not stat.S_ISREG(about.st_mode) or about.st_size > LARGEST:
            return None
        content = opened.read(LARGEST)
    return content if content.startswith(PICTURE) else None


def copy(source, target, name):
    if not NAME.fullmatch(name):
        return
    content = picture(f"{source}/{name}")
    if content is None:
        return
    with open(f"{target}/new", "wb") as new:
        new.write(content)
    os.replace(f"{target}/new", f"{target}/{name}")  # never half a picture


def remove(target, name):
    if NAME.fullmatch(name):
        try:
            os.unlink(f"{target}/{name}")
        except FileNotFoundError:
            pass


def copy_all(source, target):
    for name in os.listdir(target):
        remove(target, name)
    for name in os.listdir(source):
        copy(source, target, name)


def main(source, target):
    # Brave may never have been started.
    os.makedirs(source, mode=0o700, exist_ok=True)
    libc = ctypes.CDLL(None, use_errno=True)
    watch = libc.inotify_init1(os.O_CLOEXEC)
    mask = CLOSE_WRITE | MOVED_FROM | MOVED_TO | DELETE
    if watch < 0 or libc.inotify_add_watch(watch, os.fsencode(source), mask) < 0:
        raise OSError(ctypes.get_errno(), f"cannot watch {source}")
    copy_all(source, target)
    while True:
        events = os.read(watch, 65536)
        while events:
            _, kind, _, length = struct.unpack_from("iIII", events)
            name = os.fsdecode(events[16:16 + length].rstrip(b"\0"))
            events = events[16 + length:]
            if kind & OVERFLOW:
                copy_all(source, target)
            elif kind & (DELETE | MOVED_FROM):
                remove(target, name)
            elif kind & (CLOSE_WRITE | MOVED_TO):
                copy(source, target, name)
            else:
                sys.exit(f"{source} is gone")  # systemd starts it again


if __name__ == "__main__":
    main(*sys.argv[1:])
