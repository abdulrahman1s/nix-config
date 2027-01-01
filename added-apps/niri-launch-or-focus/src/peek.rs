//! Mod+D: "peek" floating windows, stashed as small slivers in the bottom
//! corners. Two slots, one for each corner.
//!
//! On press:
//!   * The focused floating window is in a slot: restore it on the current
//!     workspace, at its saved position.
//!   * It is in no slot: peek it into a free slot, the right one first, or bump
//!     the older slot if both are full.
//!   * No floating window has the focus: peek the last restored one again, or
//!     else restore the slot that was filled last.
//!
//! `restore-right` and `restore-left` are for the hot corners (config/waycorner)
//! and touch only that slot, `swap` exchanges the two.

use std::fs;
use std::path::PathBuf;
use std::time::SystemTime;

use serde_json::{Value, json};

use crate::niri::{Niri, Result};

const USAGE: &str =
    "Usage: peek-floating-window [restore-right | restore-left | swap] [width] [height]";

#[derive(Debug, Clone, Copy, PartialEq)]
enum Corner {
    Left,
    Right,
}
use Corner::{Left, Right};

impl Corner {
    fn other(self) -> Self {
        match self {
            Left => Right,
            Right => Left,
        }
    }

    fn file(self) -> &'static str {
        match self {
            Left => "active-left",
            Right => "active-right",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum Mode {
    Toggle,
    Slot(Corner),
    Swap,
}

struct Peek<'a> {
    niri: &'a mut Niri,
    /// As they were when the key was pressed.
    windows: Vec<Value>,
    screen: (i64, i64),
    sliver: (i64, i64),
    state: PathBuf,
}

pub fn run(niri: &mut Niri, words: &[String]) -> Result<()> {
    let (mode, sliver) = parse(words)?;
    let runtime = std::env::var_os("XDG_RUNTIME_DIR").unwrap_or_else(|| "/tmp".into());
    let state = PathBuf::from(runtime).join("niri-peek");
    fs::create_dir_all(&state).map_err(|error| format!("{}: {error}", state.display()))?;
    let Value::Array(windows) = niri.get("Windows")? else {
        return Err("niri: no window list".into());
    };
    let output = niri.get("FocusedOutput")?;
    let side = |name: &str| output["logical"][name].as_i64();
    let (Some(width), Some(height)) = (side("width"), side("height")) else {
        return Err("No monitor has the focus".into());
    };
    let mut peek = Peek {
        niri,
        windows,
        screen: (width, height),
        sliver,
        state,
    };
    match mode {
        Mode::Toggle => peek.toggle(),
        Mode::Slot(corner) => peek.slot_only(corner),
        Mode::Swap => peek.swap(),
    }
}

fn parse(words: &[String]) -> Result<(Mode, (i64, i64))> {
    let (mode, sizes) = match words.first().map(String::as_str) {
        Some("restore-right") => (Mode::Slot(Right), &words[1..]),
        Some("restore-left") => (Mode::Slot(Left), &words[1..]),
        Some("swap") => (Mode::Swap, &words[1..]),
        _ => (Mode::Toggle, words),
    };
    let size = |index: usize, default| match sizes.get(index) {
        Some(word) => word.parse().map_err(|_| USAGE.to_string()),
        None => Ok(default),
    };
    Ok((mode, (size(0, 80)?, size(1, 60)?)))
}

/// The top left corner of a window's tile, None for one that niri has not placed.
fn position(window: &Value) -> Option<(i64, i64)> {
    let place = &window["layout"]["tile_pos_in_workspace_view"];
    let whole = |value: &Value| value.as_f64().map(|value| value.floor() as i64);
    Some((whole(&place[0])?, whole(&place[1])?))
}

impl Peek<'_> {
    fn window(&self, id: u64) -> Option<&Value> {
        self.windows.iter().find(|window| window["id"] == id)
    }

    fn is_floating(&self, id: u64) -> bool {
        self.window(id)
            .is_some_and(|window| window["is_floating"] == true)
    }

    fn focused(&self) -> Option<u64> {
        let mut all = self.windows.iter();
        all.find(|window| window["is_focused"] == true && window["is_floating"] == true)?["id"]
            .as_u64()
    }

    fn read(&self, file: &str) -> Option<String> {
        fs::read_to_string(self.state.join(file)).ok()
    }

    fn write(&self, file: &str, text: impl ToString) -> Result<()> {
        fs::write(self.state.join(file), text.to_string())
            .map_err(|error| format!("{file}: {error}"))
    }

    fn forget(&self, file: &str) {
        let _ = fs::remove_file(self.state.join(file));
    }

    /// The window in a corner. Forgets one that is closed or no longer floating.
    fn slot(&self, corner: Corner) -> Option<u64> {
        let id = self.read(corner.file())?.trim().parse().ok();
        if id.is_some_and(|id| self.is_floating(id)) {
            return id;
        }
        self.forget(corner.file());
        if let Some(id) = id {
            self.forget(&format!("pos-{id}"));
        }
        None
    }

    /// The corner that was filled last.
    fn newer(&self) -> Corner {
        let filled = |corner: Corner| {
            let file = fs::metadata(self.state.join(corner.file()));
            file.and_then(|file| file.modified())
                .unwrap_or(SystemTime::UNIX_EPOCH)
        };
        if filled(Right) > filled(Left) {
            Right
        } else {
            Left
        }
    }

    /// Relative, because absolute positions are offset by the bar.
    fn move_to(&mut self, id: u64, x: i64, y: i64) -> Result<()> {
        let Some((from_x, from_y)) = self.window(id).and_then(position) else {
            return Ok(());
        };
        let change = |pixels: i64| json!({"AdjustFixed": pixels as f64});
        let (x, y) = (change(x - from_x), change(y - from_y));
        self.niri
            .act("MoveFloatingWindow", json!({"id": id, "x": x, "y": y}))
    }

    fn move_to_corner(&mut self, id: u64, corner: Corner) -> Result<()> {
        let width = self
            .window(id)
            .and_then(|window| window["layout"]["window_size"][0].as_i64());
        let x = match corner {
            Right => self.screen.0 - self.sliver.0,
            Left => self.sliver.0 - width.unwrap_or_default(),
        };
        self.move_to(id, x, self.screen.1 - self.sliver.1)
    }

    fn peek(&mut self, id: u64, corner: Corner) -> Result<()> {
        if let Some((x, y)) = self.window(id).and_then(position) {
            self.write(&format!("pos-{id}"), format!("{x} {y}"))?;
        }
        self.move_to_corner(id, corner)?;
        // The urgent mark styles peeked windows (config/niri/rules.kdl). niri
        // ignores it on the focused window, so the focus has to go first.
        if self.niri.get("FocusedWindow")?["id"] == id {
            self.niri.act("FocusWindowPrevious", json!({}))?;
        }
        self.niri.act("SetWindowUrgent", json!({"id": id}))?;
        self.write(corner.file(), id)
    }

    fn restore(&mut self, id: u64, corner: Corner) -> Result<()> {
        self.forget(corner.file());
        let workspaces = self.niri.get("Workspaces")?;
        let mut workspaces = workspaces.as_array().into_iter().flatten();
        let current = workspaces.find(|workspace| workspace["is_focused"] == true);
        self.niri.act("UnsetWindowUrgent", json!({"id": id}))?;
        if let Some(workspace) = current {
            let to = json!({"window_id": id, "focus": false, "reference": {"Id": workspace["id"]}});
            self.niri.act("MoveWindowToWorkspace", to)?;
        }
        self.niri.focus(id)?;
        let file = format!("pos-{id}");
        let saved = self.read(&file).and_then(|saved| {
            let (x, y) = saved.trim().split_once(' ')?;
            Some((x.parse().ok()?, y.parse().ok()?))
        });
        self.forget(&file);
        match saved {
            Some((x, y)) => self.move_to(id, x, y)?,
            None => self.niri.act("CenterColumn", json!({}))?,
        }
        self.write("last", id)
    }

    fn peek_or_bump(&mut self, id: u64) -> Result<()> {
        let slots = (self.slot(Right), self.slot(Left));
        let corner = match slots {
            (None, _) => Right,
            (_, None) => Left,
            (Some(right), Some(left)) => {
                let older = self.newer().other();
                self.restore(if older == Right { right } else { left }, older)?;
                older
            }
        };
        self.peek(id, corner)?;
        self.forget("last");
        Ok(())
    }

    fn toggle(&mut self) -> Result<()> {
        let (right, left) = (self.slot(Right), self.slot(Left));
        if let Some(id) = self.focused() {
            return if right == Some(id) {
                self.restore(id, Right)
            } else if left == Some(id) {
                self.restore(id, Left)
            } else {
                self.peek_or_bump(id)
            };
        }
        // What was just put away comes back before the other corner is emptied.
        if let Some(last) = self.read("last") {
            let last = last.trim().parse().ok();
            let last = last.filter(|id| self.is_floating(*id));
            if let Some(id) = last.filter(|id| right != Some(*id) && left != Some(*id)) {
                return self.peek_or_bump(id);
            }
            self.forget("last");
        }
        match (right, left) {
            (Some(right), Some(left)) => match self.newer() {
                Right => self.restore(right, Right),
                Left => self.restore(left, Left),
            },
            (Some(right), None) => self.restore(right, Right),
            (None, Some(left)) => self.restore(left, Left),
            (None, None) => Ok(()),
        }
    }

    /// Empties the corner, or fills it with the floating window that has the
    /// focus, or else had it last.
    fn slot_only(&mut self, corner: Corner) -> Result<()> {
        let other = self.slot(corner.other());
        if let Some(id) = self.slot(corner) {
            return self.restore(id, corner);
        }
        let recent = || {
            let floating = self
                .windows
                .iter()
                .filter(|window| window["is_floating"] == true && window["id"].as_u64() != other);
            let focused = |window: &&Value| {
                let time = &window["focus_timestamp"];
                (time["secs"].as_u64(), time["nanos"].as_u64())
            };
            floating.max_by_key(focused)?["id"].as_u64()
        };
        match self.focused().or_else(recent) {
            Some(id) if Some(id) != other => {
                self.peek(id, corner)?;
                self.forget("last");
                Ok(())
            }
            _ => Ok(()),
        }
    }

    fn swap(&mut self) -> Result<()> {
        let slots = [(Right, self.slot(Right)), (Left, self.slot(Left))];
        for (corner, id) in slots {
            if let Some(id) = id {
                self.move_to_corner(id, corner.other())?;
            }
        }
        for (corner, id) in slots {
            match id {
                Some(id) => self.write(corner.other().file(), id)?,
                None => self.forget(corner.other().file()),
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arguments() {
        let given = |line: &str| {
            let words: Vec<String> = line.split_whitespace().map(str::to_owned).collect();
            parse(&words)
        };
        assert_eq!(given(""), Ok((Mode::Toggle, (80, 60))));
        assert_eq!(given("100 50"), Ok((Mode::Toggle, (100, 50))));
        assert_eq!(given("swap 100"), Ok((Mode::Swap, (100, 60))));
        assert_eq!(given("restore-left"), Ok((Mode::Slot(Left), (80, 60))));
        assert!(given("restore").is_err());
    }

    #[test]
    fn positions_round_down() {
        let at = |place: Value| position(&json!({"layout": {"tile_pos_in_workspace_view": place}}));
        assert_eq!(at(json!([-10.5, 20.9])), Some((-11, 20)));
        assert_eq!(at(Value::Null), None);
    }
}
