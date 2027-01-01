# Features

[Back to the README](README.md)

```
 _   _ _______   ______   _____
| \ | |_   _\ \ / / __ \ / ____|
|  \| | | |  \ V / |  | | (___
| . ` | | |   > <| |  | |\___ \
| |\  |_| |_ / . \ |__| |____) |
|_| \_|_____/_/ \_\____/|_____/

        my personal NixOS config
```

This is the NixOS configuration for my PC, `abdulrahman@nixos`; my MacBook shares
most of it ([`hosts/macbook`](hosts/macbook)). It's not a
framework or a starter template - just the actual system I use every day, kept
in a flake so I can rebuild it from scratch.

A lot of it is ordinary NixOS. The parts I actually spent time on are the
**niri desktop**, the **app sandboxing**, an **ephemeral root** that wipes back
to blank on every boot, and some **boot / kernel / terminal tuning**, so that's
mostly what these notes cover. If you run NixOS, there might be a couple of ideas
worth borrowing.

```text
Limine ─▶ ly ─▶ niri ─▶ noctalia ─▶ apps, each in its own bubblewrap sandbox
            │
            ├─ helper scripts in config/niri/ wiring niri's IPC into behavior
            ├─ vicinae launcher with Nix-built extensions
            └─ a small LAN HTTP server I drive from iOS Shortcuts
```

## A look at it

Everything is a dark [adw-gtk3](https://github.com/lassekongo83/adw-gtk3) theme
(GTK 3 + 4), tweaked with `nwg-look`. Ghostty with the Pure prompt and fastfetch,
and Nautilus:

<p>
  <img src="assets/screenshots/ghostty.png" width="49%" alt="Ghostty terminal running fastfetch">
  <img src="assets/screenshots/nautilus.png" width="49%" alt="Nautilus file manager">
</p>

The vicinae launcher (`Mod+S`):

<img src="assets/screenshots/vicinae.png" width="72%" alt="vicinae launcher">

## Boot: Limine, with Windows

[`hardware-configuration.nix`](hardware-configuration.nix) uses
[Limine](https://limine-bootloader.org/) instead of GRUB - EFI, a 4K graphical
menu in a Catppuccin Mocha palette, branding stripped, 3-second timeout.

The dual-boot entry is the bit I like. Rather than hardcoding a path to
`bootmgfw.efi`, it uses Limine's `efi_boot_entry` protocol:

```kdl
/Windows
    protocol: efi_boot_entry
    entry: Windows Boot Manager
```

That resolves the firmware's "Windows Boot Manager" EFI variable at boot time,
so Windows keeps working even when an update moves its loader - there's no
chainload path to maintain. The Windows NTFS volumes also `x-systemd.automount`
under `/mnt` (with `windows_names` + `nofail`), so I can browse them from NixOS
when I need to.

## Ephemeral root and home

Both the `root` and `home` btrfs subvolumes are rolled back to an empty snapshot
on every boot. Nothing survives a reboot unless it's on an explicit keep-list, so
the machine always comes up in the same clean state and any state that matters is
something I consciously decided to keep.

[`system/impermanence.nix`](system/impermanence.nix) is two pieces:

- A `rollback` service that runs **in the initrd**, before the real root mounts.
  It deletes `root` and `home` (and any nested subvolumes) and restores them from
  pristine `*-blank` snapshots:

  ```nix
  for sub in root home; do
    btrfs subvolume delete "/btrfs-tmp/$sub"
    btrfs subvolume snapshot "/btrfs-tmp/$sub-blank" "/btrfs-tmp/$sub"
  done
  ```

- [nix-community/impermanence](https://github.com/nix-community/impermanence)
  bind-mounts the keep-list back out of a third subvolume, `/persist`, which is
  never wiped. System state (`/var/lib/nixos` for stable uid/gid maps,
  NetworkManager connections, Bluetooth pairings, Docker, the journal) and a
  hand-picked set of `$HOME` paths (the flake repo itself, `~/.ssh`, the browser
  profile, shell history, app logins) live there. Sandboxed apps name their own
  data in `persist`, next to their permissions.

Two things this buys, both nice: the keep-list *is* the documentation of what
state the system actually depends on, and because `/persist` is mounted in the
initrd (`neededForBoot`) the agenix identity at `/persist/root/.ssh/agenix_ed25519`
is readable early enough to decrypt secrets before any service wants them.

## The niri desktop

[niri](https://github.com/YaLTeR/niri) is a scrollable-tiling compositor -
windows live on an infinite horizontal strip instead of a grid. Out of the box
it's pretty minimal, so most of what makes it usable for me lives in the helper
scripts under [`config/niri/`](config/niri/), which mostly just wrap `niri msg`
IPC into behavior I wanted.

A few of the keybinds:

| Keys | What it does |
| --- | --- |
| `Mod+X` / `Mod+Shift+X` | New terminal, focused on *that* window; Shift cycles existing ones |
| `Mod+B` | Raise Brave - press again to jump back to where you were |
| `Mod+M` / `Mod+Y` | YouTube Music as a small floating PWA / YouTube maximized, raise-or-launch |
| `Mod+Tab` | Alt-tab, but only within the focused app's windows |
| `Mod+F` | Maximize if tiled, fullscreen if floating |
| `Mod+D` / `Mod+Shift+D` | Peek the floating window into a corner / swap the two corners |
| `Mod+scroll` | Move between columns (wraps; also works over the floating layer) |
| `Shift+scroll` / `Mod+Shift+scroll` | Switch workspace / move the column to the next one |
| `Win+Space` | Toggle keyboard US ⇄ Arabic |

Every bind has a `hotkey-overlay-title`, so `Mod+Shift+/` shows a readable cheat
sheet.

The helpers behind them, one compiled program under several names, since every
key press starts it:

- **[`niri-launch-or-focus`](added-apps/niri-launch-or-focus/src/main.rs)** - launch the
  app if it's closed, raise it if it's open, cycle if there are several. When it
  launches it polls niri's window list briefly so it focuses the *new* window
  instead of racing the compositor. `--toggle-previous` makes the key bounce you
  back to the previous window if the app's already focused.

- **[`peek-floating-window`](added-apps/niri-launch-or-focus/src/peek.rs)** - the one I'm
  most happy with. It stashes floating windows into the bottom corners as small
  slivers, two slots, LIFO restore. It re-peeks the window you just put away
  before popping a different corner, can be driven from hot corners via
  `waycorner`, swaps corners, and bumps the older slot when both are full. It
  tags peeked windows with niri's urgency flag and [`rules.kdl`](config/niri/rules.kdl)
  styles those (dimmed, rounded, no shadow), so urgency doubles as the "is
  peeked" marker. It moves windows with relative deltas to work around a couple
  of niri CLI quirks - the comments explain why.

- **[`niri-dynamic-float`](modules/niri-dynamic-float.nix)** - niri only checks
  `open-floating` when a window opens, so windows that change their title later
  (Brave DevTools detaching, a Bitwarden popup) don't get caught. This is a
  small systemd service that watches niri's event stream and floats them after
  the fact. Rules are declared in Nix and baked into the
  [Python](modules/niri-dynamic-float.py) at build time.

- The smaller ones: [`cycle-same-app`](added-apps/niri-launch-or-focus/src/main.rs) (app-scoped
  alt-tab), [`focus-column`](config/niri/focus-column) (runs `focus-tiling`
  first so scroll doesn't no-op over a float),
  [`maximize-window`](added-apps/niri-launch-or-focus/src/maximize.rs) (float vs. tile), and
  [`niri-launch-or-focus-webapp`](added-apps/niri-launch-or-focus/src/main.rs) for
  treating Brave PWAs as real apps.

[`rules.kdl`](config/niri/rules.kdl) also gives any window that's currently a
screencast target a red focus ring, so I don't share the wrong one into a call.
Workspaces are named (`main` for browsers, `dev` for editors/terminals) with
apps routed to them, animations are critically-damped springs, and there's a
4K@240 + 1080p@165 dual-monitor setup.

## Sandboxed apps

GUI apps live in [`added-apps/`](added-apps) and run in the sandbox of
[Nixbox](https://github.com/abdulrahman1s/nixbox), which began in this repo: a wrapper over
[NixPak](https://github.com/nixpak/nixpak)/bubblewrap. Default is deny: each app
gets a private `/tmp`, a zeroed `/etc/machine-id`, TIOCSTI protection,
die-with-parent - and then only the paths, devices, and D-Bus names it actually
needs.

Things worth noting:

- **Offline unless asked.** bubblewrap defaults network to `true` upstream, so
  this sets it `false` (with `mkDefault`) and the `network` preset opts back in.
- **Presets** for `wayland`, `gpu`, `audio`, `microphone`, `usb`, `webcam`, `portals`,
  `secrets`, etc. - each a tight set of binds. The `gpu` one only exposes the
  `/sys` subtrees the drivers read, not all of `/sys`.
- **Per-launch path binding** ([`path-binding.nix`](https://github.com/abdulrahman1s/nixbox/blob/main/nix/sandbox/path-binding.nix)):
  open a file with a sandboxed app and it binds just that path (or its parent,
  for sidecar files), up to 16 paths per launch, and refuses to bind `/`,
  `$HOME` or the session's runtime directory. There are
  [tests](https://github.com/abdulrahman1s/nixbox/blob/main/nix/sandbox/tests/pathbinding.nix) for it.
- **A restricted Wayland socket.** A sandbox never gets niri's own socket. Each
  launch registers a `wp_security_context_v1` listener
  ([`wayland-context.c`](https://github.com/abdulrahman1s/nixbox/blob/main/nix/sandbox/wayland-context.c)), so niri hides
  screen capture, clipboard managers, virtual input and layer-shell from it.
- **Launcher actions stay sandboxed.** The exported desktop entry has every
  `Exec` rewritten, including "New Incognito Window", which upstream points at
  the bare binary.
- **Chromium's "profile in use" lock** is solved by sharing its singleton socket
  directory between launches - not by `--no-sandbox` or a shared PID namespace.

Brave, MPV, Minecraft, and the UMU/Proton launchers all use it. The browser is
the tightest one - it runs as its own system user, so nothing else running as me
can read its profile, and it sees only Downloads, Documents and Pictures.

## ly and vicinae

[ly](https://github.com/fairyglade/ly) is the display manager - a small TUI
greeter on the framebuffer, no Xorg login stack. Both outputs are forced to a
common 4K boot mode so it centers properly.

[vicinae](https://github.com/vicinaehq/vicinae) is the launcher (`Mod+S`) -
Raycast-style, also handling clipboard history (`Mod+V`) and an emoji picker
(`Mod+E`). [`modules/vicinae.nix`](modules/vicinae.nix) builds its extensions
through Nix (including a `mkRayCastExtension` that sparse-checks one extension
out of Raycast's monorepo) and symlinks them into place with tmpfiles.

## Kernel and tuning

The kernel is the
[CachyOS one built for `x86-64-v3`](https://github.com/xddxdd/nix-cachyos-kernel)
(`linuxPackages-cachyos-latest-x86_64-v3`), via a binary-cached overlay. I use
it for the BORE scheduler and the desktop-latency config, and the `v3` build
lets the compiler assume AVX2/FMA, which stock nixpkgs doesn't.

[`system/optimization.nix`](system/optimization.nix) has the rest, each setting
commented with why it's there:

- zram (zstd, 75% of RAM) instead of disk swap, so `vm.swappiness` is set high
  (100) and swap readahead off - the opposite of disk-swap advice, on purpose.
- `/tmp` on tmpfs, BBR + `fq` for networking, `vm.max_map_count` maxed for
  Proton/Wine, raised inotify limits for IDEs and Docker.
- `ananicy-cpp` with the CachyOS rules, `earlyoom` to avoid kernel OOM hangs,
  and a niri-specific NVIDIA profile ([`graphics.nix`](system/graphics.nix))
  that caps the free-buffer-pool reuse to lower compositor VRAM use.

GC, store optimization, btrfs scrub, and fstrim are on timers.

## Terminal

The shell ([`terminal/shell.nix`](terminal/shell.nix) +
[`config/zsh/common.zsh`](config/zsh/common.zsh)) is zsh with vi-mode, Atuin
on `Ctrl-R`, fzf (`Ctrl-T`/`Alt-C`, `**<Tab>`), fzf-tab,
history-substring-search, and zoxide bound as `cd`. History is 100k,
de-duplicated and shared, and leading-space commands aren't saved. Ghostty
windows remember the last directory I was in.

Some of the functions I use most:

| Command | What it does |
| --- | --- |
| `copy` / `paste` | Clipboard. `copy <file>` stages the file into `~/Downloads` with an ASCII-safe name so Brave's sandbox can read it and Chromium doesn't choke on odd codepoints |
| `mp3` / `mp4` | yt-dlp wrappers with quality presets; saves the file and copies it to the clipboard |
| `record` | `gpu-screen-recorder` with an fzf picker for container/codec/quality/fps/audio (or `-d` for defaults) |
| `vram` | Per-process VRAM usage with a bar graph |
| `tunnel <port>` | Cloudflare quick-tunnel, prints just the URL |
| `upload` / `shorten` / `gist` | Share a file / shorten a URL / make a gist - each copies the result back |
| `ex` | Extract just about any archive format |

To update the system, run `os upgrade` (`os upgrade --status` shows whether an
update is waiting). To apply config edits, run `rebuild`.

Apps pinned to their own release (Claude Code, Codex, Brave, PhotoCraft...) update
on their own, up to three at once, without touching nixpkgs: `os apps` opens the Nixbox window and
`os upgrade claude` does the same from a terminal. Downloads can be paused, survive
dropped connections and reboots, and take a speed limit.

The window also installs the full system update: it shows what is new on GitHub, whether
CI has built it into the binary cache, and picks the newest version that needs no compiling (with a processor limit, and it can be
cancelled without touching the config), lists known security flaws that matter, shows
the size of every app and its dependencies as rings, and frees disk space.

It is also an app store: Discover searches nixpkgs and installs with a click (or `nixbox add vlc`), and every
app's page has switches for what it may use (or `nixbox permissions vlc --deny network`).

Its + button (or `nixbox add <GitHub link>`) adds an app from its GitHub releases:
Claude or Codex writes the package, it is built and started once in isolation, and windowed
apps get a sandbox whose permissions are shown first. Remove on the Sizes page (or
`nixbox remove <app>`) takes an app out of the config after proving that nothing else changes,
then offers to delete its settings and free its space. The assistant, model and effort can be chosen, and
what it thinks and writes is shown live. Fix… on an added app has it repaired, or changes its permissions.

The clock button (or `nixbox history`) lists what was updated, added and removed; each entry can be undone.

The Activity page (or `nixbox activity`) shows screen time, processor, memory, internet and disk use per app, and
when each used the camera, the microphone or the screen. It is recorded on this computer only and kept for 90 days.
A full system update leaves apps that have their own Update button at their version. While it runs,
pointing at a square tells which app the package belongs to.

Plus the usual aliases: `ls` → eza, `:q` to exit, `please` for sudo.

## Remote control from my phone

[`modules/remote-control.nix`](modules/remote-control.nix) runs an unprivileged
Python HTTP server ([source](modules/remote-control-server.py)) bound only to
the wired LAN address. An authorization token generated at
`/etc/remote-control.token` is passed through systemd credentials. Read-only
operations use `GET`; lock, unlock, clipboard writes, shutdown, and reboot use
`POST`. Narrow polkit rules permit only the two logind power actions, while
Wayland operations run as my user.

## Secrets

[agenix](https://github.com/ryantm/agenix). Encrypted `.age` files in
[`secrets/`](secrets/) (safe to commit), recipient keys in
[`secrets/secrets.nix`](secrets/secrets.nix). Each is decrypted at activation to
`/run/agenix/<name>` with a key only root can read, and handed to services via systemd `LoadCredential`, not an
env var. Tracked: Cloudflare Tunnel token, NextDNS upstream.
