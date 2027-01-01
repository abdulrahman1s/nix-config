# My NixOS config

Everything my two computers run, in one repo. I use it every day, so it changes
all the time.

| | |
| --- | --- |
| **PC** | Ryzen, RTX 5090, CachyOS kernel. Home and root are wiped at every boot |
| **MacBook Pro** | M4 Pro with [Aurora Silicon NixOS](https://github.com/aurora-silicon/nixos-aurora) |

Both have the same desktop: [niri](https://github.com/niri-wm/niri),
[Noctalia](https://github.com/noctalia-dev/noctalia), Vicinae, Ghostty and zsh.
Apps with a window run in a sandbox, managed by [Nixbox](https://github.com/abdulrahman1s/nixbox).

![Ghostty](assets/screenshots/ghostty.png)

More screenshots and the details are in [features.md](features.md).

## What is special about it

**Apps open at once.** The key press is all it takes:

- The file manager, the browser and the terminal already run in the background, so
  a key only asks them for a window. A file manager window takes about 30 ms.
- Those keys run ahead of everything else, and one CPU thread is kept free for the
  desktop. It stays quick while the other threads compile.
- I patched niri to start programs faster, and a new shell has all its files parsed
  in advance.

**I hardly need the mouse.** My usual apps each have a key that opens them, or jumps
to them when they are already open:

| Key | |
| --- | --- |
| `Mod+X` `Mod+B` `Mod+N` | Terminal, browser, files |
| `Mod+Space` `Mod+V` `Mod+E` | Launcher, clipboard history, emoji |
| `Mod+M` `Mod+Y` | YouTube Music and YouTube as apps |
| `Mod+Tab` | Next window of the same app |
| `Mod+D` | Tuck a floating window into a corner; touch the corner to get it back |
| `Mod+F` `Mod+O` | Maximize, overview |
| `Ctrl+Alt+Delete` | What is eating my CPU, even when everything hangs |

All of them are in [`binds.kdl`](config/niri/binds.kdl).

**Apps get only what they need.** No setup is perfectly safe, but a bad app here does
not get far:

- Apps with a window are sandboxed, with a few exceptions. They see the folders I
  allow, and have no internet, sound, microphone or webcam unless I say so.
- Sandboxed Wayland apps cannot record the screen behind my back, read the clipboard in
  the background or type for me.
- The browser runs as a user of its own. Other programs cannot read its passwords
  or cookies, and it only sees the folders I share with it.
- On the PC, whatever I did not choose to keep is gone after a reboot.
- Secrets are in this repo only in encrypted form, and DNS is encrypted too.
- A small watcher tells me about strange things: new open ports, wrong passwords,
  runaway programs.

## Things I made for it

- [Nixbox](https://github.com/abdulrahman1s/nixbox): an app store for my own config, with permissions for each app
- [qsh](https://github.com/abdulrahman1s/qsh): say what you want, get the shell command
- [github-fs](https://github.com/abdulrahman1s/github-fs): my GitHub repos as a folder
- [Kammil](https://github.com/abdulrahman1s/kammil): AI autocomplete in every app
- [Task Window](https://github.com/abdulrahman1s/task-window): Ctrl+Alt+Delete, but it helps
- [iclip](https://github.com/abdulrahman1s/iclip): one clipboard for the PC and my iPhone
- [Linux Snitch](https://github.com/abdulrahman1s/linux-snitch): which programs connect to the
  internet, and whether they may
- [steam-cleaner](https://github.com/abdulrahman1s/steam-cleaner): deletes leftovers in Steam game folders

## How I use it

```bash
rebuild            # apply what I changed
os upgrade         # update everything, already built by CI
os upgrade <app>   # update one app
os apps            # the Nixbox window
```

## Where things are

| | |
| --- | --- |
| [`configuration.nix`](configuration.nix) | The PC starts here |
| [`hosts/macbook`](hosts/macbook) | The MacBook starts here |
| [`system`](system), [`modules`](modules), [`services`](services), [`terminal`](terminal) | The parts, most of them shared |
| [`added-apps`](added-apps) | One folder for each app |
| [`config`](config) | Dotfiles, linked into `~/.config` |
| [`recovery`](recovery) | A small rescue system for the PC |
| [`cloudflare/nix-cache`](cloudflare/nix-cache) | My build cache, filled by GitHub Actions |

## Want to use something?

Take whatever you like. Don't install the whole thing: it has my disks, my
screens and my secrets in it, and it would wipe your home folder at every boot.

[MIT](LICENSE)
