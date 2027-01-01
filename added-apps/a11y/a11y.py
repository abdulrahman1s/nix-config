"""Read and operate desktop apps through the AT-SPI accessibility tree.

There is no pointer tool on this desktop, so this is how an agent presses a
button or fills a field in a native (non-browser) app: by its name and role,
not by screen coordinates.

  a11y apps                          running apps that expose a tree
  a11y tree APP [--depth N]          elements with their paths, roles, names, states
  a11y find APP TEXT [--role ROLE]   elements whose name or description contains TEXT
  a11y actions APP PATH              actions an element offers
  a11y do APP PATH [ACTION]          run an action (default: the first, usually click/press)
  a11y text APP PATH                 read an element's text
  a11y set-text APP PATH TEXT        replace an editable element's text
  a11y focus APP PATH                give an element keyboard focus

APP matches an app name case-insensitively (substring). PATH is the
slash-separated child-index path printed by `tree` and `find`, e.g. 0/2/5.
"""

import argparse
import sys
import warnings

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402,F401

# get_action_name and get_text are deprecated in libatspi but still the only
# accessors PyGObject exposes; keep the warnings out of the output.
warnings.filterwarnings("ignore", category=DeprecationWarning)

# Huge trees (a browser, a long list) are cut off rather than walked forever.
MAX_NODES = 5000


def die(msg):
    print(f"a11y: {msg}", file=sys.stderr)
    sys.exit(1)


def apps():
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is not None:
            yield app


def find_app(name):
    matches = [a for a in apps() if name.lower() in (a.get_name() or "").lower()]
    if not matches:
        die(f"no accessible app matches {name!r}; see `a11y apps`")
    exact = [a for a in matches if (a.get_name() or "").lower() == name.lower()]
    return (exact or matches)[0]


def resolve(app, path):
    node = app
    for part in filter(None, path.split("/")):
        child = node.get_child_at_index(int(part))
        if child is None:
            die(f"path {path} does not exist (stopped at {part})")
        node = child
    return node


def states(node):
    interesting = {
        Atspi.StateType.FOCUSED: "focused",
        Atspi.StateType.CHECKED: "checked",
        Atspi.StateType.SELECTED: "selected",
        Atspi.StateType.EDITABLE: "editable",
        Atspi.StateType.SHOWING: "showing",
    }
    st = node.get_state_set()
    out = [label for s, label in interesting.items() if st.contains(s)]
    if node.get_role() == Atspi.Role.APPLICATION:
        return out
    # GTK 4 reports SENSITIVE but not ENABLED; either means usable.
    if not (st.contains(Atspi.StateType.ENABLED) or st.contains(Atspi.StateType.SENSITIVE)):
        out.append("disabled")
    return out


def describe(node, path):
    role = node.get_role_name() or "?"
    name = node.get_name() or ""
    desc = node.get_description() or ""
    extra = f"  ({desc})" if desc and desc != name else ""
    flags = ",".join(states(node))
    return f"{path or '.'}\t{role}\t{name!r}{extra}\t[{flags}]"


def walk(node, path="", depth=0, max_depth=None, counter=None):
    counter = counter if counter is not None else [0]
    if counter[0] >= MAX_NODES:
        return
    counter[0] += 1
    yield node, path, depth
    if max_depth is not None and depth >= max_depth:
        return
    for i in range(node.get_child_count()):
        child = node.get_child_at_index(i)
        if child is not None:
            yield from walk(child, f"{path}/{i}".lstrip("/"), depth + 1, max_depth, counter)


def cmd_apps(_):
    for app in apps():
        print(f"{app.get_name()}\tpid={app.get_process_id()}\twindows={app.get_child_count()}")


def cmd_tree(a):
    for node, path, depth in walk(find_app(a.app), max_depth=a.depth):
        if a.all or depth == 0 or node.get_state_set().contains(Atspi.StateType.SHOWING):
            print("  " * depth + describe(node, path))


def cmd_find(a):
    needle = a.text.lower()
    for node, path, _ in walk(find_app(a.app)):
        hay = f"{node.get_name() or ''} {node.get_description() or ''}".lower()
        if needle in hay and (not a.role or (node.get_role_name() or "") == a.role):
            print(describe(node, path))


def action_names(node):
    # The *_iface() getters return the same object; call the interface
    # functions explicitly so PyGObject picks the right overload.
    if node.get_action_iface() is None:
        return []
    return [Atspi.Action.get_action_name(node, i) for i in range(Atspi.Action.get_n_actions(node))]


def cmd_actions(a):
    names = action_names(resolve(find_app(a.app), a.path))
    print("\n".join(names) if names else "(no actions)")


def cmd_do(a):
    node = resolve(find_app(a.app), a.path)
    names = action_names(node)
    if not names:
        die("element has no actions")
    index = names.index(a.action) if a.action else 0
    if a.action and a.action not in names:
        die(f"no action {a.action!r}; available: {', '.join(names)}")
    ok = Atspi.Action.do_action(node, index)
    print(f"{names[index]}: {'ok' if ok else 'failed'}")


def cmd_text(a):
    node = resolve(find_app(a.app), a.path)
    if node.get_text_iface() is None:
        print(node.get_name() or "")
    else:
        print(Atspi.Text.get_text(node, 0, Atspi.Text.get_character_count(node)))


def cmd_set_text(a):
    node = resolve(find_app(a.app), a.path)
    if node.get_editable_text_iface() is None:
        die("element is not editable text")
    print("ok" if Atspi.EditableText.set_text_contents(node, a.value) else "failed")


def cmd_focus(a):
    node = resolve(find_app(a.app), a.path)
    if node.get_component_iface() is None:
        die("element cannot take focus")
    print("ok" if Atspi.Component.grab_focus(node) else "failed")


def main():
    p = argparse.ArgumentParser(prog="a11y", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("apps").set_defaults(fn=cmd_apps)
    t = sub.add_parser("tree")
    t.add_argument("app")
    t.add_argument("--depth", type=int)
    t.add_argument("--all", action="store_true", help="include elements not currently showing")
    t.set_defaults(fn=cmd_tree)
    f = sub.add_parser("find")
    f.add_argument("app")
    f.add_argument("text")
    f.add_argument("--role", help="e.g. 'push button', 'text', 'check box', 'menu item'")
    f.set_defaults(fn=cmd_find)
    for name, fn in (("actions", cmd_actions), ("text", cmd_text), ("focus", cmd_focus)):
        s = sub.add_parser(name)
        s.add_argument("app")
        s.add_argument("path")
        s.set_defaults(fn=fn)
    d = sub.add_parser("do")
    d.add_argument("app")
    d.add_argument("path")
    d.add_argument("action", nargs="?")
    d.set_defaults(fn=cmd_do)
    s = sub.add_parser("set-text")
    s.add_argument("app")
    s.add_argument("path")
    s.add_argument("value")
    s.set_defaults(fn=cmd_set_text)
    a = p.parse_args()
    try:
        a.fn(a)
    except GLib.GError as e:
        # The app refused or went away (e.g. focus on an element that cannot take it).
        die(f"{a.cmd} failed: {e.message or e}")


if __name__ == "__main__":
    main()
