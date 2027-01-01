//! Mod+F: a maximize that keeps the gaps, and toggles back.
//!
//! niri has this for columns only. A floating window gets the size of the
//! working area without the gaps, and its old size on the next press.

use std::path::Path;
use std::thread::sleep;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

use crate::niri::{Niri, Result};

/// `gaps` in config/niri/layout.kdl.
const GAP: i64 = 10;

pub fn run(niri: &mut Niri) -> Result<()> {
    let window = niri.get("FocusedWindow")?;
    let Some(id) = window["id"].as_u64() else {
        return Ok(());
    };
    if window["is_floating"] != true {
        return niri.act("MaximizeColumn", json!({}));
    }
    let state = format!("/tmp/niri-maximize-{id}");
    for (action, mut arguments) in changes(&window, Path::new(&state))? {
        arguments["id"] = json!(id);
        niri.act(action, arguments)?;
    }
    // niri centers by the size that the app has now, so only once it has
    // resized. This moves windows that did not take the wanted size.
    let end = Instant::now() + Duration::from_millis(300);
    while Instant::now() < end {
        sleep(Duration::from_millis(3));
        let all = niri.get("Windows")?;
        let mut all = all.as_array().into_iter().flatten();
        match all.find(|now| now["id"] == id) {
            Some(now) if size(now) == size(&window) => (),
            Some(_) => break,
            None => return Ok(()),
        }
    }
    niri.act("CenterWindow", json!({"id": id}))
}

/// Width and height in whole pixels.
fn size(window: &Value) -> Option<(i64, i64)> {
    let size = &window["layout"]["window_size"];
    Some((size[0].as_i64()?, size[1].as_i64()?))
}

type Action = (&'static str, Value);

fn changes(window: &Value, state: &Path) -> Result<Vec<Action>> {
    let resize = |action, change: Value| (action, json!({"change": change}));
    // In the working area, so without the bar.
    let place = |x: i64, y: i64| {
        let to = |pixels: i64| json!({"SetFixed": pixels as f64});
        ("MoveFloatingWindow", json!({"x": to(x), "y": to(y)}))
    };
    let Some(current) = size(window) else {
        return Err("niri: a window without a size".into());
    };
    if let Some(old) = std::fs::read_to_string(state).ok().and_then(|s| parse(&s)) {
        let _ = std::fs::remove_file(state);
        let middle = |large: i64, small: i64| GAP + (large - small) / 2;
        return Ok(vec![
            resize("SetWindowWidth", json!({"SetFixed": old.0})),
            resize("SetWindowHeight", json!({"SetFixed": old.1})),
            place(middle(current.0, old.0), middle(current.1, old.1)),
        ]);
    }
    std::fs::write(state, format!("{} {}\n", current.0, current.1))
        .map_err(|error| format!("{}: {error}", state.display()))?;
    Ok(vec![
        resize("SetWindowWidth", json!({"SetProportion": 100.0})),
        resize("SetWindowHeight", json!({"SetProportion": 100.0})),
        resize("SetWindowWidth", json!({"AdjustFixed": -2 * GAP})),
        resize("SetWindowHeight", json!({"AdjustFixed": -2 * GAP})),
        place(GAP, GAP),
    ])
}

fn parse(saved: &str) -> Option<(i64, i64)> {
    let (width, height) = saved.trim().split_once(' ')?;
    Some((width.parse().ok()?, height.parse().ok()?))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn grows_and_returns() {
        let state = std::env::temp_dir().join(format!("maximize-test-{}", std::process::id()));
        let window = |width, height| json!({"layout": {"window_size": [width, height]}});
        let grown = changes(&window(640, 480), &state).unwrap();
        let corner = json!({"x": {"SetFixed": 10.0}, "y": {"SetFixed": 10.0}});
        assert_eq!(grown[4], ("MoveFloatingWindow", corner));
        assert_eq!(std::fs::read_to_string(&state).unwrap(), "640 480\n");

        let back = changes(&window(1900, 1000), &state).unwrap();
        assert_eq!(back[0].1, json!({"change": {"SetFixed": 640}}));
        assert_eq!(back[1].1, json!({"change": {"SetFixed": 480}}));
        let middle = json!({"x": {"SetFixed": 640.0}, "y": {"SetFixed": 270.0}});
        assert_eq!(back[2], ("MoveFloatingWindow", middle));
        assert!(!state.exists());
    }
}
