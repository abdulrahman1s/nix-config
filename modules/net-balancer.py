#!@python3@/bin/python3
"""
net-balancer — give the focused niri window's app priority on the download link.

Downloads are shaped after they arrive: tc on the WAN interface restores a
conntrack mark onto each incoming packet and redirects it to an IFB device,
where HTB puts marked packets in the foreground class and everything else in
the background class. nftables sets that mark on a connection whenever its
socket belongs to the focused app's cgroup, on every outgoing packet, so a
running download changes class as soon as focus moves.

Subcommands: `run` (the daemon), `setup`, `cleanup`, and `focus CGROUP...`
(mark the given cgroups as focused without niri, for testing).
"""

import argparse
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import time

CGROUP_ROOT = "/sys/fs/cgroup"
TABLE = "net_balancer"
# How often the focused app's cgroups are looked up again without a niri event:
# an X11 app's processes can start after its window, and a cgroup can be replaced.
REFRESH_SECONDS = 10
RECONNECT_SECONDS = 5


def log(message):
    print(message, file=sys.stderr, flush=True)


def run(cmd, check=True, stdin=None):
    result = subprocess.run(
        cmd, input=stdin, text=True, capture_output=True, check=False
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"{' '.join(cmd)} failed ({result.returncode}): {result.stderr.strip()}"
        )
    return result


# ── Shaping setup ────────────────────────────────────────────


def nft_table(mark):
    keep = 0xFFFFFFFF ^ mark
    return f"""
table inet {TABLE} {{
	chain mark_focused {{
		ct mark and {mark:#x} != {mark:#x} ct mark set ct mark or {mark:#x}
		accept
	}}

	chain focused {{
	}}

	chain output {{
		type filter hook output priority mangle; policy accept;
		jump focused
		ct mark and {mark:#x} != 0 ct mark set ct mark and {keep:#x}
	}}
}}
"""


def setup(args):
    cleanup(args)
    try:
        build(args)
    except BaseException:
        cleanup(args)
        raise


def build(args):
    wan, ifb, mark = args.wan, args.ifb, args.mark
    rate, fg_rate = f"{args.rate_kbit}kbit", f"{args.fg_rate_kbit}kbit"
    bg_rate, bg_ceil = f"{args.bg_rate_kbit}kbit", f"{args.bg_ceil_kbit}kbit"
    # HTB derives quantum from rate/r2q; at tens of Mbit that exceeds the kernel's
    # sane maximum and logs a warning, so set it explicitly (10 full frames).
    quantum = ["quantum", "15140"]

    run(["ip", "link", "add", "name", ifb, "type", "ifb"])
    run(["ip", "link", "set", "dev", ifb, "up"])
    run(["tc", "qdisc", "add", "dev", ifb, "root", "handle", "1:", "htb", "default", "20"])
    run(["tc", "class", "add", "dev", ifb, "parent", "1:", "classid", "1:1",
         "htb", "rate", rate, "ceil", rate, *quantum])
    # Foreground: guaranteed most of the link, may take all of it, borrows first.
    run(["tc", "class", "add", "dev", ifb, "parent", "1:1", "classid", "1:10",
         "htb", "rate", fg_rate, "ceil", rate, "prio", "0", *quantum])
    # Background: a small guaranteed share so it never starves, capped below the link.
    run(["tc", "class", "add", "dev", ifb, "parent", "1:1", "classid", "1:20",
         "htb", "rate", bg_rate, "ceil", bg_ceil, "prio", "1", *quantum])
    run(["tc", "qdisc", "add", "dev", ifb, "parent", "1:10", "handle", "10:", "fq_codel"])
    run(["tc", "qdisc", "add", "dev", ifb, "parent", "1:20", "handle", "20:", "fq_codel"])
    run(["tc", "filter", "add", "dev", ifb, "parent", "1:", "protocol", "all", "prio", "1",
         "handle", f"{mark:#x}/{mark:#x}", "fw", "classid", "1:10"])

    run(["tc", "qdisc", "add", "dev", wan, "handle", "ffff:", "ingress"])
    # Local-network traffic (LAN transfers, Remote Play, port 8901) is not limited
    # by the internet link, so it skips the shaper entirely.
    # tc requires one protocol per filter priority: IPv4 at 1, IPv6 at 2.
    for cidr in args.exempt:
        proto, prio = ("ipv6", "2") if ":" in cidr else ("ip", "1")
        run(["tc", "filter", "add", "dev", wan, "parent", "ffff:", "protocol", proto,
             "prio", prio, "flower", "src_ip", cidr, "action", "ok"])
    # Ingress runs before netfilter, so act_ctinfo looks the connection up itself
    # and copies only our mark bit into the packet mark.
    run(["tc", "filter", "add", "dev", wan, "parent", "ffff:", "protocol", "all",
         "prio", "10", "matchall",
         "action", "ctinfo", "cpmark", f"{mark:#x}",
         "action", "mirred", "egress", "redirect", "dev", ifb])

    run(["nft", "-f", "-"], stdin=nft_table(mark))
    log(
        f"shaping {wan} downloads at {rate}: focused app first, "
        f"background capped at {bg_ceil}"
    )


def cleanup(args):
    # Fail open: each step is independent, so a half-built setup is removed too.
    run(["nft", "delete", "table", "inet", TABLE], check=False)
    run(["tc", "qdisc", "del", "dev", args.wan, "handle", "ffff:", "ingress"], check=False)
    run(["ip", "link", "del", "dev", args.ifb], check=False)


# ── Focus → cgroups ──────────────────────────────────────────


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def process_cgroup(pid):
    text = read_text(f"/proc/{pid}/cgroup")
    if not text:
        return None
    for line in text.splitlines():
        if line.startswith("0::/"):
            return line[4:].strip()
    return None


def unit_cgroup(path):
    """Widen a process cgroup to its unit (scope or service) so helper processes
    of the same app that sit in sub-cgroups are covered as well."""
    parts = path.split("/")
    for index, part in enumerate(parts):
        if index == 0 or re.fullmatch(r"user@\d+\.service", part):
            continue
        if part.endswith(".scope") or part.endswith(".service"):
            return "/".join(parts[: index + 1])
    return path


def is_xwayland_satellite(pid):
    # comm is readable for any process (exe needs ptrace access) but is cut to
    # 15 characters, e.g. ".xwayland-satel" for the Nix-wrapped binary.
    comm = read_text(f"/proc/{pid}/comm") or ""
    return "xwayland-sat" in comm


def processes_named(names, uid):
    """Cgroups of this user's processes whose comm is one of `names`."""
    wanted = {name[:15] for name in names}
    cgroups = set()
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != uid:
                continue
        except OSError:
            continue
        comm = read_text(f"/proc/{entry}/comm")
        if comm is None or comm.strip() not in wanted:
            continue
        path = process_cgroup(entry)
        if path:
            cgroups.add(unit_cgroup(path))
    return cgroups


def focused_cgroups(window, x11_rules, uid):
    if not window:
        return set()
    pid = window.get("pid")
    path = process_cgroup(pid) if pid is not None else None
    if path is not None and not is_xwayland_satellite(pid):
        return {unit_cgroup(path)}

    # X11 windows report xwayland-satellite's pid, which lives in niri's own
    # cgroup, and a window can outlive the process that connected it. Find the
    # app's processes by name instead.
    app_id = window.get("app_id") or ""
    if not app_id:
        return set()
    names = [app_id]
    for rule in x11_rules:
        if re.search(rule["appId"], app_id):
            names.extend(rule["processes"])
    satellite = unit_cgroup(path) if path else None
    return {cg for cg in processes_named(names, uid) if cg != satellite}


# ── nftables focus rules ─────────────────────────────────────


def cgroup_key(path):
    """Identify a cgroup by path and inode: nft resolves the path to the inode
    when the rule is added, so a cgroup recreated under the same name needs a
    new rule."""
    try:
        return (path, os.stat(os.path.join(CGROUP_ROOT, path)).st_ino)
    except OSError:
        return None


def apply_focus(paths):
    rules = [f"flush chain inet {TABLE} focused"]
    for path in sorted(paths):
        if re.search(r'["\\\n]', path):
            log(f"skipping cgroup with unexpected characters: {path!r}")
            continue
        level = path.count("/") + 1
        rules.append(
            f'add rule inet {TABLE} focused socket cgroupv2 level {level} "{path}" goto mark_focused'
        )
    run(["nft", "-f", "-"], stdin="\n".join(rules) + "\n")


class Focus:
    def __init__(self, x11_rules):
        self.x11_rules = x11_rules
        self.uid = os.getuid()
        self.windows = {}
        self.focused_id = None
        self.applied = None

    def handle(self, event):
        if "WindowsChanged" in event:
            windows = event["WindowsChanged"]["windows"]
            self.windows = {w["id"]: w for w in windows}
            self.focused_id = next((w["id"] for w in windows if w.get("is_focused")), None)
        elif "WindowOpenedOrChanged" in event:
            window = event["WindowOpenedOrChanged"]["window"]
            self.windows[window["id"]] = window
            if window.get("is_focused"):
                self.focused_id = window["id"]
            elif window["id"] != self.focused_id:
                return  # e.g. a background window's title changed
        elif "WindowClosed" in event:
            window_id = event["WindowClosed"]["id"]
            self.windows.pop(window_id, None)
            if self.focused_id == window_id:
                self.focused_id = None
        elif "WindowFocusChanged" in event:
            self.focused_id = event["WindowFocusChanged"]["id"]
        else:
            return
        self.sync()

    def clear(self):
        self.windows = {}
        self.focused_id = None
        self.sync()

    def sync(self):
        window = self.windows.get(self.focused_id)
        paths = focused_cgroups(window, self.x11_rules, self.uid)
        keys = {key for key in map(cgroup_key, paths) if key}
        if keys == self.applied:
            return
        try:
            apply_focus({path for path, _ in keys})
        except RuntimeError as error:
            # A cgroup can vanish between lookup and rule load; retry on refresh.
            log(str(error))
            self.applied = None
            return
        self.applied = keys
        app = window.get("app_id") if window else None
        targets = ", ".join(sorted(path.rsplit("/", 1)[-1] for path, _ in keys)) or "none"
        log(f"foreground: {app or 'nothing'} → {targets}")


# ── niri event stream ────────────────────────────────────────


def niri_sockets():
    configured = os.environ.get("NIRI_SOCKET")
    if configured:
        return [configured]
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    found = []
    try:
        names = os.listdir(runtime_dir)
    except OSError:
        return []
    for name in names:
        if not (name.startswith("niri.") and name.endswith(".sock")):
            continue
        path = os.path.join(runtime_dir, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        if stat.S_ISSOCK(st.st_mode):
            found.append((st.st_mtime_ns, path))
    return [path for _, path in sorted(found, reverse=True)]


def connect_niri():
    for path in niri_sockets():
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(path)
            sock.sendall(b'"EventStream"\n')
            return sock
        except OSError:
            sock.close()
    return None


def follow_niri(focus):
    sock = connect_niri()
    if sock is None:
        return
    log("connected to niri")
    sock.settimeout(REFRESH_SECONDS)
    buffer = b""
    try:
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                focus.sync()
                continue
            if not chunk:
                return
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and "Err" in message:
                    raise RuntimeError(f"niri refused the event stream: {message['Err']}")
                if isinstance(message, dict):
                    focus.handle(message)
    finally:
        sock.close()
        log("niri connection closed")


def daemon(args):
    def stop(_signum, _frame):
        raise SystemExit(0)  # a requested stop is a clean exit, not a failure

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    setup(args)
    focus = Focus(args.x11_rules)
    try:
        while True:
            try:
                follow_niri(focus)
            except (OSError, RuntimeError) as error:
                log(f"niri stream error: {error}")
            # No compositor (logged out, restarting): nothing is in the foreground.
            focus.clear()
            time.sleep(RECONNECT_SECONDS)
    finally:
        cleanup(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("command", choices=["run", "setup", "cleanup", "focus"])
    parser.add_argument("cgroups", nargs="*", help="cgroup paths for `focus`")
    parser.add_argument("--wan", required=True, help="interface downloads arrive on")
    parser.add_argument("--ifb", default="ifb-netbal")
    parser.add_argument("--rate-kbit", type=int, required=True)
    parser.add_argument("--fg-rate-kbit", type=int, required=True)
    parser.add_argument("--bg-rate-kbit", type=int, required=True)
    parser.add_argument("--bg-ceil-kbit", type=int, required=True)
    parser.add_argument("--mark", type=lambda v: int(v, 0), default=0x01000000)
    parser.add_argument("--exempt", action="append", default=[], help="source CIDR to leave unshaped")
    parser.add_argument("--x11-rules", type=json.loads, default=[],
                        help='JSON list of {"appId": regex, "processes": [comm, ...]}')
    args = parser.parse_args()

    if args.command == "run":
        daemon(args)
    elif args.command == "setup":
        setup(args)
    elif args.command == "cleanup":
        cleanup(args)
    elif args.command == "focus":
        apply_focus({unit_cgroup(path.strip("/")) for path in args.cgroups})


if __name__ == "__main__":
    main()
