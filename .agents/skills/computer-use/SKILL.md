---
name: computer-use
description: Use the user's live desktop (niri on Wayland). Screenshot a window, monitor or region; read or set the clipboard; list, focus and arrange windows; type keys into an app; OCR the screen; send notifications; open files and URLs; record the screen; control audio (output device incl. monitor speakers, volume, mute, per-app streams, media players); press buttons and fill fields in native apps through the accessibility tree; wait for windows; noctalia shell (DND, theme, lock, media); Bluetooth and network status; monitor brightness. Hand web interaction to the chrome-devtools skill.
---

# Computer use

This is the user's daily-driver desktop: the **niri** Wayland compositor with
the noctalia shell. There is no X11 desktop, so `xdotool`, `xclip`, `scrot`
and `import` do not work. Use the tools below.

Everything here touches the user's real session. Prefer reading (screenshots,
window lists) over acting. Before typing into a window, closing one or
changing focus while the user may be working, say what you are about to do.

## Windows and monitors

```bash
niri msg -j windows          # id, app_id, title, workspace_id, is_focused, pid
niri msg -j focused-window
niri msg -j workspaces       # id, idx, name, output, is_active
niri msg -j outputs          # monitors, modes, logical position and scale
niri msg -j focused-output
```

Find a window by app or title with `jq`, then act on its id:

```bash
id=$(niri msg -j windows | jq -r '.[] | select(.app_id=="brave-origin") | .id' | head -n1)
niri msg action focus-window --id "$id"
niri msg action close-window --id "$id"          # ask first
niri msg action move-window-to-workspace --window-id "$id" 3
niri msg action spawn -- ghostty                 # launch detached from your shell
```

Run `niri msg action --help` and `niri msg action <name> --help` for the full
list. Do not use `niri msg pick-window` or `pick-color`; they wait for a mouse
click from the user.

## Screenshots

Use the bundled helper, `scripts/shot` in this skill's directory. It prints
the saved PNG path.

```bash
shot=~/.claude/skills/computer-use/scripts/shot   # or ~/.agents/skills/...
$shot window                     # focused window
$shot window 142 /tmp/x.png      # by niri id; works on other workspaces too
$shot output                     # focused monitor (grim)
$shot output DP-2
$shot all                        # every monitor
$shot region 1477,0 800x600      # logical global coordinates, see outputs
```

- Prefer `window <id>` over a full-screen capture. It captures only that
  window, even when it is on another workspace or covered.
- niri's own screenshot actions always overwrite the clipboard. The helper
  saves and restores it; never call `niri msg action screenshot*` directly.
- Captures are full resolution (a 2x-scaled monitor gives ~3800px wide
  images). Downscale before viewing to save context:
  `magick in.png -resize 1600x out.png`. Crop with `-crop WxH+X+Y`.
- Write screenshots to your scratch or temp directory, not the repository.

## Reading text from the screen

When you need the text rather than the picture, OCR it (English and Arabic
data are installed):

```bash
tesseract shot.png - -l eng          # or -l eng+ara
```

For a browser page, get the page text through the chrome-devtools
MCP tools (`take_snapshot`) instead; it is exact.

## Clipboard

```bash
wl-paste --list-types                # what is offered
wl-paste -n                          # text, no trailing newline
wl-paste -t image/png > clip.png     # an image
printf %s "text" | wl-copy           # set text
wl-copy -t image/png < img.png       # set an image
```

- Setting the clipboard replaces what the user copied. Do it only when asked
  or when it is the point of the task, and say so.
- `cliphist list` / `cliphist decode <id>` read the clipboard history. It can
  hold passwords and private messages: read it only when the user asks you to
  find something they copied earlier.
- To hand the user a file that will be pasted into Brave, use the zsh `copy`
  function from `config/zsh/common.zsh`, not raw `wl-copy` of a `file://` URI;
  it works around a Brave crash with non-ASCII file names.

## Keyboard input

`wtype` sends keys to the **focused** window through the virtual-keyboard
protocol. Focus the target first and confirm with `niri msg -j focused-window`
right before typing; otherwise the keys land in whatever has focus, often the
user's terminal.

```bash
niri msg action focus-window --id "$id"
wtype 'hello world'
wtype -k Return
wtype -M ctrl -k l -m ctrl           # Ctrl+L
wtype -M ctrl -M shift -k t -m shift -m ctrl
```

Never type secrets with `wtype`.

`wtype` types through the **active keyboard layout**. The user switches
between English (US) and Arabic; check before typing and switch if needed:

```bash
niri msg -j keyboard-layouts          # {"names":[...],"current_idx":0}
niri msg action switch-layout 0       # by index; or `next` / `prev`
```

Switch back afterwards if you changed it.

## Clicking buttons in native apps (accessibility tree)

There is **no pointer tool** (no ydotool, dotool or wlrctl), so you cannot
move the mouse or click at coordinates. Instead, `a11y` operates widgets by
role and name through the AT-SPI accessibility tree. It is exact: no OCR, no
coordinates, and it works on windows that are covered or on other workspaces.

```bash
a11y apps                              # apps that expose a tree
a11y find calculator '7' --role button  # prints PATH, role, name, [states]
a11y tree calculator --depth 6         # showing elements: PATH, role, name, [states]
a11y tree calculator --all             # include hidden ones (other tabs, closed menus)
a11y actions calculator 0/0/1/3        # e.g. click, press, activate, toggle
a11y do calculator 0/0/1/3             # run the first action; or name one
a11y text calculator 0/0/0/2           # read a label or text field
a11y set-text calculator 0/0/0/2 '6*7' # replace an editable field's contents
a11y focus calculator 0/0/0/2          # keyboard focus, then use wtype
```

- APP is a case-insensitive substring of the name `a11y apps` prints.
  PATHs are child indexes; they change when the UI changes, so re-run `find`
  rather than reusing an old PATH after the window has changed.
- Prefer `find` with a name and role over walking the whole tree; large apps
  produce thousands of nodes (the walk stops at 5000).
- After an action, verify by reading text back with `a11y text`/`find` or a
  screenshot.
- Coverage: GTK and Qt apps expose full trees. Chromium and Electron apps
  often expose only the window until a screen reader is detected. Apps in a
  NixPak sandbox (most of `added-apps/`) cannot reach the accessibility bus and do
  not appear. Games and other custom-drawn windows expose nothing.
- When `a11y` cannot reach an element: web pages go through chrome-devtools;
  otherwise use keyboard shortcuts with `wtype`, the app's CLI or D-Bus
  interface, or ask the user to click.

Like typing, actions here change the user's real apps. Say what you are about
to press, and never submit, send, delete or pay without the user's go-ahead.

## Browser

For anything inside a web page (navigate, click, fill forms, read the DOM,
screenshot a page), load the **chrome-devtools** skill and use the
`chrome-devtools` MCP tools. They control Brave Agent, a separate browser for
agents: run `brave-agent` in the background if they cannot connect. It has none
of the user's logins; ask the user to sign in there when a site needs one. The
user's own Brave (`app_id` `brave-origin`) runs as another system user and
cannot be controlled or read, on purpose.

A plain public page or API needs no browser: fetch it with `curl` or your
fetch tool. To just show the user a page, `xdg-open https://...`.

## Opening things and notifying

```bash
xdg-open ~/Downloads/report.pdf      # default app for a file or URL
notify-send 'Agent' 'Build finished' # desktop notification
notify-send -u critical 'Agent' 'Needs your input'
```

A notification is a good way to get the user's attention when a long task
finishes or you are blocked on them.

## Waiting for the desktop to change

Do not guess with `sleep` after launching an app or opening a dialog. niri
streams events as JSON lines; wait for the one you need, with a timeout:

```bash
# wait up to 15s for a window with app_id 'org.gnome.Calculator' to open
timeout 15 niri msg -j event-stream | jq -c --unbuffered \
  'select(.WindowOpenedOrChanged.window.app_id? == "org.gnome.Calculator") | .WindowOpenedOrChanged.window' \
  | head -n1
```

Other useful events: `WindowFocusChanged`, `WindowClosed`,
`WorkspaceActivated`, `KeyboardLayoutSwitched`. The stream starts with the
full current state (`WindowsChanged`, `WorkspacesChanged`), so a window that
already exists also matches its `WindowsChanged` entry; check
`niri msg -j windows` first.

## Shell, launcher and desktop settings

The panel, notifications, OSDs and quick settings are the **noctalia** shell.
Control it with `noctalia msg <command>` (`noctalia msg --help` lists all):

```bash
noctalia msg status                         # JSON: locked, bar, open panel
noctalia msg notification-dnd-status        # Do Not Disturb; -set on|off / -toggle
noctalia msg media toggle                   # play/pause the active player; next, previous, ...
noctalia msg volume-set 40                  # same sink as wpctl's default, with an OSD
noctalia msg mic-mute                       # toggle
noctalia msg theme-mode-get                 # dark/light; theme-mode-set / -toggle
noctalia msg nightlight-toggle
noctalia msg caffeine-enable                # stop the screen idling; -disable after
noctalia msg wallpaper-get                  # wallpaper-set [connector] <path>
noctalia msg dpms-off                       # monitors off; dpms-on
noctalia msg session lock                   # lock, suspend, logout, reboot, shutdown
```

- `session` actions other than `lock` end the user's work: never run them
  unless the user asked for exactly that. `lock` only when asked.
- `caffeine-enable` (or `systemd-inhibit --what=idle <cmd>` around one
  command) keeps a long recording or demo from blanking; turn it off again.
- Changing theme, wallpaper or night light is visible and persistent; do it
  only when asked.
- `noctalia msg bluetooth-*`, `wifi-*` and `network-toggle` also exist, but
  see the next section before using them.

The app launcher is **Vicinae**: `vicinae open`, `vicinae toggle`,
`vicinae deeplink '<link>'` (see https://docs.vicinae.com/deeplinks). To
start an app, prefer `niri msg action spawn -- <cmd>`.

## Bluetooth and network

```bash
bluetoothctl devices Paired               # paired devices with MAC and name
bluetoothctl info <MAC>                   # Connected: yes/no, battery when exposed
bluetoothctl connect <MAC>                # disconnect <MAC>
bluetoothctl show | grep -E 'Powered|PowerState'
rfkill list                               # soft/hard blocks
nmcli -t -f DEVICE,TYPE,STATE,CONNECTION device
nmcli connection show --active
```

- Connecting headphones moves the default audio sink to them; afterwards
  check `wpctl status` (see Audio).
- If Bluetooth is `Powered: no` or `PowerState: off-blocked`, check
  `rfkill list` for a soft block first: noctalia's Airplane Mode runs
  `rfkill block all`, and Wi-Fi recovers on its own but Bluetooth does not.
  `rfkill unblock bluetooth` clears it (a boot service in
  `system/bluetooth.nix` does the same at startup); tell the user.
- Do not disconnect the wired connection (`enp6s0`) or toggle networking:
  your own session runs over it. Router, Wi-Fi network and internet questions
  go to the **router-info** skill.

## Monitor brightness

External monitors are controlled over DDC/CI with `ddcutil` (VCP code `10` is
brightness, `12` contrast, `60` input source):

```bash
ddcutil detect --brief                    # display numbers and models
ddcutil --display 1 getvcp 10             # current and max brightness
ddcutil --display 1 setvcp 10 60          # absolute
ddcutil --display 1 setvcp 10 + 10        # relative
```

- Match the model in `ddcutil detect` to `niri msg -j outputs` (`model`)
  before changing anything; display numbers are not connector names.
- DDC is slow (around 0.1–0.5s per call); do not loop calls quickly.
- Never `setvcp 60` (input source) unless asked: switching input blanks that
  screen until someone switches it back on the monitor.
- Brightness changes are stored in the monitor, not in the system; report the
  old value so it can be restored.

## Audio

Audio is PipeWire with WirePlumber. Use `wpctl`, `pw-dump`, `pw-metadata`,
`pw-play` and `pw-record`. `pactl`, `pamixer` and `playerctl` are **not**
installed. Changing outputs, volume or mute is audible to the user: say what
you are changing, and report the old value so it can be restored.

```bash
wpctl status                     # devices, sinks, sources, streams; * = default
wpctl list audio sinks           # id, node.name, default marker
wpctl inspect <id>               # all properties of a device, node or stream
wpctl get-volume @DEFAULT_AUDIO_SINK@
wpctl set-volume @DEFAULT_AUDIO_SINK@ 0.5     # or 5%+ / 5%-; never above 1.0
wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle
wpctl set-default <sink-or-source-id>
```

`@DEFAULT_AUDIO_SOURCE@` is the microphone counterpart. Ids change between
sessions; always look them up, never reuse ids from memory.

### Monitor speakers (HDMI / DisplayPort)

Every monitor's speakers hang off the **one** GPU audio device ("GB202 High
Definition Audio Controller"), and only one of its outputs is active at a time:
each output is a separate *profile*. The sink's name in `wpctl status` shows the
monitor currently in use, e.g. `[BenQ EX2510S]`. To send audio to a different
monitor, map the monitor's name to its profile, then switch profile:

```bash
dev=$(pw-dump | jq -r '.[] | select(.type=="PipeWire:Interface:Device" and (.info.props."device.description"|test("GB202"))) | .id')
# route index, name, available, monitor name, profile index
pw-dump | jq -r --argjson d "$dev" '.[] | select(.id==$d) | .info.params.EnumRoute[]
  | "\(.index)\t\(.name)\t\(.available)\t\(.info as $i | [range(1;$i|length;2) as $k
  | select($i[$k]=="device.product.name") | $i[$k+1]][0] // "-")\tprofiles=\(.profiles)"'
wpctl set-profile "$dev" <profile-index>   # first profile listed for that monitor
wpctl status | sed -n '/Sinks:/,/Sources:/p'   # confirm the sink now names it
wpctl set-default <new-sink-id>            # pin it as the configured default
```

- Monitor names match `niri msg -j outputs` (`model`), so "the OLED" or "the
  Samsung" can be resolved there first. Currently the Samsung Odyssey G80SD
  (DP-2) is the OLED and the BenQ EX2510S (HDMI-A-1) is the other screen.
- A route with `available` `no` has nothing connected or a monitor that is
  off/asleep; it cannot be selected until the monitor wakes.
- Switching profile recreates the sink at the new monitor's own saved volume,
  which may be much lower or higher; check it with `get-volume` afterwards.
- Playing streams follow the default sink automatically unless an app pinned
  its own target.
- WirePlumber saves the choice in `~/.local/state/wireplumber`, which is
  persisted by `system/impermanence.nix`, so it survives reboots.

### Per-app streams

The `Streams:` block of `wpctl status` lists each app's playback with its id.
`wpctl set-volume <stream-id> 0.3` and `set-mute <stream-id> 1` act on one app.
To move a single app to another sink without changing the default:

```bash
pw-metadata <stream-id> target.object <sink-node.name>   # node.name from `wpctl list audio sinks`
pw-metadata -d <stream-id> target.object                 # back to following the default
```

### Testing and media players

```bash
pw-play /run/current-system/sw/share/sounds/freedesktop/stereo/bell.oga
pw-record --target @DEFAULT_AUDIO_SOURCE@ /tmp/mic.wav                    # SIGINT to stop
```

Play a test sound only when the user asked; record the microphone only when
the user asked for it. Media players (Brave tabs, mpv, Spotify) are reached
over MPRIS on the session bus, since `playerctl` is absent:

```bash
busctl --user list | awk '/org.mpris.MediaPlayer2/{print $1}'
busctl --user call <bus-name> /org/mpris/MediaPlayer2 org.mpris.MediaPlayer2.Player PlayPause
busctl --user get-property <bus-name> /org/mpris/MediaPlayer2 org.mpris.MediaPlayer2.Player Metadata
```

## Screen recording

`gpu-screen-recorder` records on the GPU. Run it in the background and stop
it with SIGINT so the file is finalized:

```bash
gpu-screen-recorder -w DP-2 -f 30 -o /tmp/rec.mp4 &   # a monitor; or -w focused
pid=$!
# ... do the thing ...
kill -INT "$pid"; wait "$pid"
```

Get monitor names from `gpu-screen-recorder --list-monitors`. Record only
when the user asked for it.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `niri msg` fails: no socket | `NIRI_SOCKET` is unset in your environment. Find it with `ls /run/user/$UID/niri.*.sock` and export it. |
| `wl-paste`, `grim` or `wtype` fail: no display | Export `WAYLAND_DISPLAY` (usually `wayland-1`; see `ls /run/user/$UID/wayland-*`). |
| Black or empty window capture | The window may be minimized to a tray or not yet mapped; check `niri msg -j windows`. |
| Clipboard came back empty after a screenshot | The previous owner offered no readable type; tell the user. |
| No sound, but the stream shows in `wpctl status` | The default sink may be a monitor that is asleep or off (its route `available` `no`), or the wrong monitor's profile. Check the sink name in `wpctl status`; see Audio. |
| A monitor output is missing from the sinks | Only one GPU audio profile is active at a time; switch profile (Audio → Monitor speakers). |
| Sound stopped after the monitor slept | Waking the monitor brings the route back; if not, re-run `wpctl set-profile` with the same index. |
| `a11y apps` errors "Couldn't connect to accessibility bus" | `services.gnome.at-spi2-core` is off or not yet active in this session; it needs the rebuilt system and a new login. |
| `a11y apps` does not list an app | It is sandboxed, Chromium/Electron, or custom-drawn; see the accessibility section for fallbacks. |
| `ddcutil` says permission denied on `/dev/i2c-*` | The user is not in the `i2c` group in this login yet; it needs the rebuilt system and a new login. |
| `ddcutil detect` finds no display | The monitor has DDC/CI turned off in its own on-screen menu. |
