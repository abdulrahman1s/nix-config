//! What the keys in config/niri/binds.kdl do when niri has no action for it,
//! mainly opening an app or focusing the window it already has.
//!
//! One program under several names, see `main`. It runs on every press of its
//! keys, so it is compiled and talks to niri itself: as scripts, most of the time
//! went into starting an interpreter and a new process for every step.

mod maximize;
mod niri;
mod peek;

use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Command, ExitCode, Stdio};
use std::thread::sleep;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

use crate::niri::{Niri, Result};

const USAGE: &str = "Usage: niri-launch-or-focus <command> [--id <app_id>] [options]

Runs the command and focuses its new window.

  --id <app_id>       the window's app ID (default: the command)
  --focus-existing    focus an open window instead, and cycle through several
  --toggle-previous   with it: go back when the app is already focused
  --tui               run the command in a terminal, through launch-tui

With URGENT=1 in the environment the command too runs before other programs.
Only for commands that end at once: whatever they leave running keeps it.";

const WEBAPP_USAGE: &str = "Usage: niri-launch-or-focus-webapp <address> [--profile <name>]

Opens the site as a Brave web app, or focuses the window it already has.";

#[derive(Debug, Default, PartialEq)]
struct Options {
    command: String,
    app: String,
    focus_existing: bool,
    toggle_previous: bool,
}

/// None when only the help is wanted.
fn parse(words: impl IntoIterator<Item = String>) -> Result<Option<Options>> {
    let mut words = words.into_iter().peekable();
    let (mut options, mut tui) = (Options::default(), false);
    while let Some(word) = words.next() {
        match word.as_str() {
            "-h" | "--help" => return Ok(None),
            "--id" if words.peek().is_some_and(|next| !next.starts_with('-')) => {
                options.app = words.next().unwrap_or_default();
            }
            "--tui" => tui = true,
            "--toggle-previous" => options.toggle_previous = true,
            "--focus-existing" => options.focus_existing = true,
            text if !text.starts_with('-') && options.command.is_empty() => options.command = word,
            _ => return Err(format!("Unexpected argument: {word}\n{USAGE}")),
        }
    }
    if options.command.is_empty() {
        return Err(USAGE.into());
    }
    if options.app.is_empty() {
        options.app.clone_from(&options.command);
    }
    if tui {
        options.command.insert_str(0, "launch-tui ");
    }
    Ok(Some(options))
}

#[derive(Debug, PartialEq)]
struct Window {
    id: u64,
    focused: bool,
}

fn windows(niri: &mut Niri, app: &str) -> Result<Vec<Window>> {
    Ok(of_app(&niri.get("Windows")?, app))
}

fn of_app(answer: &Value, app: &str) -> Vec<Window> {
    let all = answer.as_array().into_iter().flatten();
    all.filter(|window| window["app_id"] == app)
        .filter_map(|window| {
            Some(Window {
                id: window["id"].as_u64()?,
                focused: window["is_focused"] == true,
            })
        })
        .collect()
}

/// The window to focus, None for the one that had the focus before.
fn next(windows: &[Window], toggle_previous: bool) -> Option<u64> {
    match windows.iter().position(|window| window.focused) {
        Some(_) if toggle_previous => None,
        Some(focused) => Some(windows[(focused + 1) % windows.len()].id),
        None => Some(windows[0].id),
    }
}

fn launch_or_focus(niri: &mut Niri, options: &Options) -> Result<()> {
    let before = windows(niri, &options.app)?;
    if options.focus_existing && !before.is_empty() {
        return match next(&before, options.toggle_previous) {
            Some(window) => niri.focus(window),
            None => niri.act("FocusWindowPrevious", json!({})),
        };
    }

    Command::new("sh")
        .args(["-c", &options.command])
        .env_remove("URGENT")
        .stdin(Stdio::null())
        .process_group(0)
        .spawn()
        .map_err(|error| format!("sh: {error}"))?;
    if options.focus_existing {
        return Ok(());
    }
    let end = Instant::now() + Duration::from_secs(5);
    while Instant::now() < end {
        let new = windows(niri, &options.app)?
            .into_iter()
            .map(|window| window.id);
        let new = new.filter(|id| before.iter().all(|window| window.id != *id));
        if let Some(window) = new.max() {
            return niri.focus(window);
        }
        sleep(Duration::from_millis(3));
    }
    Err(format!("{} opened no window", options.app))
}

/// Focuses the next window of the app that has the focus.
fn cycle_same_app(niri: &mut Niri) -> Result<()> {
    let all = niri.get("Windows")?;
    let mut each = all.as_array().into_iter().flatten();
    let focused = each.find(|window| window["is_focused"] == true);
    let Some(app) = focused.and_then(|window| window["app_id"].as_str()) else {
        return Ok(());
    };
    match of_app(&all, app) {
        same if same.len() > 1 => next(&same, false).map_or(Ok(()), |id| niri.focus(id)),
        _ => Ok(()),
    }
}

/// None when only the help is wanted.
fn webapp(words: &[String]) -> Result<Option<Options>> {
    let words: Vec<&str> = words.iter().map(String::as_str).collect();
    let (site, profile) = match words[..] {
        ["-h" | "--help"] => return Ok(None),
        [site] | ["--profile", _, site] | [site, "--profile", _] if site.starts_with('-') => {
            return Err(WEBAPP_USAGE.into());
        }
        [site] => (site, "Default"),
        ["--profile", profile, site] | [site, "--profile", profile] => (site, profile),
        _ => return Err(WEBAPP_USAGE.into()),
    };
    // Both end up in a shell command, in these quotes.
    if site.contains('\'') || profile.contains('\'') {
        return Err(WEBAPP_USAGE.into());
    }
    Ok(Some(Options {
        command: format!("exec brave '--app=https://{site}' '--profile-directory={profile}'"),
        app: format!("brave-{site}__-{profile}"),
        focus_existing: true,
        toggle_previous: false,
    }))
}

/// Runs before all normal programs, on any CPU thread, so that a busy computer
/// does not delay a key. Without the permission (`LimitRTPRIO` in
/// system/essential-apps.nix) nothing changes.
#[allow(unsafe_code)]
fn go_first(commands_too: bool) {
    let reset = if commands_too {
        0
    } else {
        libc::SCHED_RESET_ON_FORK
    };
    // SAFETY: `priority` is a plain structure that outlives the call.
    unsafe {
        let mut priority: libc::sched_param = std::mem::zeroed();
        priority.sched_priority = 1;
        libc::sched_setscheduler(0, libc::SCHED_RR | reset, &priority);
    }
}

fn run(name: &str, words: &[String]) -> Result<()> {
    let (options, usage) = match name {
        "maximize-window" => return maximize::run(&mut Niri::connect()?),
        "cycle-same-app" => return cycle_same_app(&mut Niri::connect()?),
        "peek-floating-window" => return peek::run(&mut Niri::connect()?, words),
        "niri-launch-or-focus-webapp" => (webapp(words)?, WEBAPP_USAGE),
        _ => (parse(words.iter().cloned())?, USAGE),
    };
    match options {
        Some(options) => launch_or_focus(&mut Niri::connect()?, &options),
        None => {
            println!("{usage}");
            Ok(())
        }
    }
}

/// terminal/dotfiles.nix links the program to each of its names.
fn main() -> ExitCode {
    go_first(std::env::var_os("URGENT").is_some());
    let mut words = std::env::args();
    let name = words.next().unwrap_or_default();
    let name = Path::new(&name).file_name().unwrap_or_default();
    match run(&name.to_string_lossy(), &words.collect::<Vec<_>>()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn given(line: &str) -> Result<Option<Options>> {
        parse(line.split_whitespace().map(str::to_owned))
    }

    #[test]
    fn arguments() {
        let brave = given("brave --id brave-origin --toggle-previous --focus-existing");
        let wanted = Options {
            command: "brave".into(),
            app: "brave-origin".into(),
            focus_existing: true,
            toggle_previous: true,
        };
        assert_eq!(brave, Ok(Some(wanted)));
        let tui = given("btop --tui").unwrap().unwrap();
        assert_eq!((&*tui.command, &*tui.app), ("launch-tui btop", "btop"));
        assert_eq!(given("--help"), Ok(None));
        for wrong in ["", "--id", "a --id --tui", "a b", "a --other"] {
            assert!(given(wrong).is_err(), "{wrong}");
        }
    }

    #[test]
    fn windows_take_turns() {
        let answer = json!([
            {"id": 3, "app_id": "a", "is_focused": false}, {"id": 4, "app_id": null, "is_focused": true},
            {"id": 5, "app_id": "a", "is_focused": false},
        ]);
        let mut windows = of_app(&answer, "a");
        assert_eq!(windows.len(), 2);
        assert_eq!(next(&windows, true), Some(3));
        windows[1].focused = true;
        assert_eq!(next(&windows, false), Some(3));
        assert_eq!(next(&windows, true), None);
        windows.truncate(1);
        windows[0].focused = true;
        assert_eq!(next(&windows, false), Some(3));
    }

    #[test]
    fn webapps() {
        let words = |line: &str| {
            let words: Vec<String> = line.split_whitespace().map(str::to_owned).collect();
            webapp(&words)
        };
        let music = words("music.youtube.com").unwrap().unwrap();
        assert_eq!(music.app, "brave-music.youtube.com__-Default");
        assert!(music.command.contains("'--app=https://music.youtube.com'"));
        let other = words("--profile Work a.b").unwrap().unwrap();
        assert_eq!(other.app, "brave-a.b__-Work");
        assert_eq!(words("--help"), Ok(None));
        for wrong in ["", "--debug", "a b", "a';b", "--profile a"] {
            assert!(words(wrong).is_err(), "{wrong}");
        }
    }
}
