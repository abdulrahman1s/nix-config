"""Interactive list: mark games allowed or denied, then apply in one go."""

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static

from . import steam, updates, view
from .cli import apply_changes


class Confirm(ModalScreen[bool]):
    DEFAULT_CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical {
        width: 64; height: auto; padding: 1 2;
        border: thick $accent; background: $surface;
    }
    Confirm Horizontal { height: auto; margin-top: 1; align-horizontal: right; }
    Confirm Button { margin-left: 2; }
    """
    BINDINGS = [Binding("escape", "dismiss(False)", "Cancel")]

    def __init__(self, message):
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.message)
            with Horizontal():
                yield Button("Cancel", id="no")
                yield Button("Restart Steam and apply", id="yes", variant="primary")

    @on(Button.Pressed)
    def answer(self, event):
        self.dismiss(event.button.id == "yes")


class SteamUpdates(App):
    TITLE = "Steam updates"
    CSS = """
    #search { display: none; }
    #search.visible { display: block; }
    #status { height: 1; padding: 0 1; background: $panel; }
    DataTable { height: 1fr; }
    """
    BINDINGS = [
        Binding("space", "toggle", "Allow/deny"),
        Binding("a", "apply", "Apply"),
        Binding("slash", "search", "Search"),
        Binding("t", "toggle_tools", "Tools"),
        Binding("r", "reload", "Reload"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.root = steam.steam_root()
        self.rows = []
        self.pending = {}  # appid -> True (deny) / False (allow)
        self.show_tools = False
        self.filter = ""
        self.busy = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="Filter games…", id="search")
        yield DataTable(cursor_type="row", zebra_stripes=True)
        yield Static(id="status")
        yield Footer()

    def on_mount(self):
        table = self.query_one(DataTable)
        table.add_column("Updates", key="updates", width=9)
        table.add_column("Game", key="game")
        table.add_column("Status", key="status")
        table.add_column("App ID", key="appid")
        self.action_reload()
        table.focus()

    # ── Rendering ────────────────────────────────────────────

    def action_reload(self):
        self.rows = view.rows(self.root)
        self.render_rows()

    def visible_rows(self):
        needle = self.filter.casefold()
        return [
            row for row in self.rows
            if (row.is_game or self.show_tools or row.denied)
            and (not needle or needle in row.game.name.casefold() or needle == row.game.appid)
        ]

    def updates_cell(self, row):
        if row.game.appid in self.pending:
            return "→ deny" if self.pending[row.game.appid] else "→ allow"
        return "denied" if row.denied else "allowed"

    def render_rows(self):
        table = self.query_one(DataTable)
        current = self.current_appid()
        table.clear()
        for row in self.visible_rows():
            table.add_row(self.updates_cell(row), row.game.name, row.status, row.game.appid,
                          key=row.game.appid)
        if current is not None:
            try:
                table.move_cursor(row=table.get_row_index(current))
            except Exception:
                pass
        self.render_status()

    def render_status(self, message=None):
        if message is None:
            running = "Steam is running" if steam.steam_running() else "Steam is closed"
            count = len(self.pending)
            message = f"{running} · {count} change{'s' if count != 1 else ''} pending"
            if count:
                message += " · press a to apply"
        self.query_one("#status", Static).update(message)

    def current_appid(self):
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        return row_key.value

    # ── Actions ──────────────────────────────────────────────

    def action_toggle(self):
        appid = self.current_appid()
        if appid is None or self.busy:
            return
        row = next(r for r in self.rows if r.game.appid == appid)
        if appid in self.pending:
            del self.pending[appid]
        else:
            self.pending[appid] = not row.denied
        self.query_one(DataTable).update_cell(appid, "updates", self.updates_cell(row))
        self.render_status()

    @on(DataTable.RowSelected)
    def row_selected(self, _event):
        self.action_toggle()

    def action_toggle_tools(self):
        self.show_tools = not self.show_tools
        self.render_rows()

    def action_search(self):
        search = self.query_one("#search", Input)
        search.add_class("visible")
        search.focus()

    @on(Input.Changed, "#search")
    def search_changed(self, event):
        self.filter = event.value
        self.render_rows()

    @on(Input.Submitted, "#search")
    def search_done(self, _event):
        self.query_one(DataTable).focus()

    def key_escape(self):
        search = self.query_one("#search", Input)
        if search.has_class("visible"):
            search.value = ""
            search.remove_class("visible")
            self.query_one(DataTable).focus()

    def action_apply(self):
        if not self.pending or self.busy:
            return
        if steam.steam_running():
            self.push_screen(
                Confirm("Steam reads game manifests only when it starts, and rewrites "
                        "them when it exits. Close Steam, apply the changes, and start it again?"),
                lambda yes: yes and self.apply(restart=True),
            )
        else:
            self.apply(restart=False)

    @work(thread=True, exclusive=True)
    def apply(self, restart):
        self.busy = True
        by_id = {row.game.appid: row.game for row in self.rows}
        deny = [by_id[a] for a, d in self.pending.items() if d]
        allow = [by_id[a] for a, d in self.pending.items() if not d]
        say = lambda message: self.call_from_thread(self.render_status, message)
        try:
            failures = apply_changes(self.root, deny=deny, allow=allow,
                                     restart_steam=restart, log=say)
        except (updates.UpdateError, OSError, ValueError) as error:
            failures = [str(error)]
        self.pending.clear()
        self.busy = False
        self.call_from_thread(self.action_reload)
        if failures:
            self.call_from_thread(self.notify, "\n".join(failures), title="Not applied",
                                  severity="error", timeout=15)
        else:
            self.call_from_thread(self.notify, "Changes applied.", timeout=4)

    async def action_quit(self):
        if self.pending and not self.busy:
            self.notify("Unapplied changes: press a to apply, or q again to discard.")
            self.pending_quit = getattr(self, "pending_quit", 0) + 1
            if self.pending_quit < 2:
                return
        self.exit()


def run():
    try:
        SteamUpdates().run()
    except FileNotFoundError as error:
        raise SystemExit(f"steam-updates: {error}") from error
    return 0
