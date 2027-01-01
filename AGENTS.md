# AGENTS.md

Instructions for this personal NixOS flake. It holds a PC, the daily driver, and a
MacBook Pro; keep changes declarative, explicit, and easy to review.

| Item | Value |
| --- | --- |
| Repository | `/home/abdulrahman/system-conf` |
| User / hostname | `abdulrahman` / `nixos` (PC), `macbook` |
| Configuration entry point | `configuration.nix` (PC), `hosts/macbook/default.nix` |
| Flake configuration | `nixosConfigurations.default` (PC), `nixosConfigurations.macbook` |
| User configuration | NixOS modules; no Home Manager |
| Instruction source | `AGENTS.md`; `CLAUDE.md` is a symlink to it |

Edit this file when updating instructions. Preserve the `CLAUDE.md` symlink.
Commands below assume the repository root; replace example paths and attributes
with the actual targets.

## Working boundaries

Complete requested edits and validation without asking for approval at each step.
Keep the diff focused; avoid unrelated cleanup, input updates, and compatibility
shims. Ask only about material ambiguities the request and repository cannot resolve.

These actions require explicit authorization; permission already given in the
current task is sufficient:

- **Activation:** `rebuild`, `nixos-rebuild switch`, `boot`, or `test`, direct
  `switch-to-configuration` calls, and manual execution of activation scripts.
  A request to edit, fix, build, or validate configuration does not authorize
  activation. A successful build does not authorize it either.
- **Garbage collection or generation deletion:** `nix-collect-garbage`,
  `nix store gc`, and equivalent cleanup commands.
- **Destructive or remote Git operations:** `git push`, `git reset --hard`,
  `git rebase -i`, and other history rewrites.

The user's `rebuild` alias expands to
`nixos-rebuild switch --sudo --flake /home/abdulrahman/system-conf#default`.
It evaluates and builds as the user, then elevates for activation. Treat it as
activation, never as a build shortcut.

`os upgrade` (alias `os update`) is the only system update command: it pulls the newest
commit CI has published to the binary cache (or the one prefetched by
`services/idle-update.nix`), builds, asks, then activates. `nixbox github` is read-only:
new commits, CI and cache state. It compares `ci/flake-lock-hash` in the cache with GitHub's
`flake.lock`, so keep that key when changing `.github/scripts/nix-cache.py`.
Treat it as activation too; `os upgrade --status` is read-only.

Apps are managed by [Nixbox](https://github.com/abdulrahman1s/nixbox), the user's own program, NixOS module
and sandbox: flake input `nixbox`, checkout `~/projects/nixbox`, configured in `modules/nixbox.nix`. Change the
program, its module and the sandbox framework there. Each app is a folder in `added-apps/<id>/`, and the rest of
the configuration takes its package from `pkgs.addedApps.<id>`, never by path; use `.override` for arguments.
`config.system.build.addedApps.<id>.installed` is the version in its sandbox.

| File | |
| --- | --- |
| `app.json` | Source, category and permissions; edited by Nixbox. With it the module installs the app: sandboxed when `kind` is `gui`, natively for `cli` or `"sandbox": false`, not at all with `"install": false` |
| `package.nix` | A function for `callPackage` that also takes `src`, `version`, `extraFiles` or `pin`. Optional with `"type": "nixpkgs"`, which has no pin and is updated with the system |
| `sandbox.nix` | Sandbox arguments that `app.json` cannot express; Nixbox neither shows nor edits them |
| `module.nix` | What the rest of the system must know about the app: file associations, secrets, udev rules. Imported by `modules/nixbox.nix` |

A folder with only `package.nix` is a package of its own, such as a script: neither installed nor updated by the
module. All other versions are pinned in `versions.json`.

`os upgrade <app>` and the Nixbox window (`os apps`) update single apps; `nixbox add <package or GitHub link>`,
`nixbox remove <app>` and `nixbox permissions <app> --allow/--deny` add, remove and restrict them; all of these
activate. `nixbox check`, `nixbox search` and `nixbox permissions` without options are read-only.
`nixbox permissions <app> --suggest` asks an assistant what to allow and deny; agreeing to it activates.
Remove refuses an app that other modules use. The window's Clean Up and Generations pages delete store
paths and generations: treat them as garbage collection.

`nixbox fix <app> "<problem>"` and `nixbox undo <number>` (also Fix… and the History window) edit the
configuration and activate it; `nixbox history` is read-only. `nixbox activity [app] [--days N]` is
read-only too: screen time, resources and permission uses, recorded by the user service `nixbox-record` in
`~/.local/state/nixbox/activity.db`. It is private: do not copy it anywhere. Pins move only through an app's own update:
neither a system update nor the nightly job, which updates `flake.lock`, changes them.

## The MacBook

`hosts/macbook/` is a MacBook Pro (M4 Pro, aarch64) with Aurora Silicon NixOS: flake input
`aurora`, whose own nixpkgs it uses so that kernel and drivers come from Aurora's cache. Do not
make that nixpkgs follow ours. What both computers need is imported from the shared modules;
the modules tell them apart by the argument `isMac`. Keep the PC's system unchanged when working
on the Mac, and the other way round.

- Left out by choice: recovery, WireView, Waydroid, semantic search, Podman, Docker, and games
  other than Steam, which is Aurora's ARM version.
- No impermanence: nothing is emptied at boot, `/persist` does not exist.
- Secrets are also encrypted to the Mac's SSH host key (`secrets/secrets.nix`), which is its
  `age.identityPaths`. After adding a secret or a recipient, encrypt again with `agenix --rekey`.
- `hosts/macbook/copy-logins.sh`, run on the PC, copies the logins of Claude Code, Codex and Brave to the
  Mac. It asks for `sudo` on both and replaces Brave's data there: only the user runs it.
- Apps for both processors name their files in `assets` of `app.json` and have `hashes` in
  `versions.json`; `programs.nixbox.addedApps.exclude` keeps the PC's own apps off the Mac.
- It has to be evaluated and built on the Mac (or ARM CI, `build-cache-arm.yml`): some packages
  are built during evaluation.

## Start each task

1. Read `.agents/skills/rtk/SKILL.md`, using a file-reading tool to bootstrap when
   available. Route shell commands through `rtk` as documented there. Report a
   missing skill or executable; do not invent wrapper syntax or silently install it.
2. Run `rtk git status --short`. Inspect relevant unstaged and staged diffs before
   editing. Treat all pre-existing changes, including untracked files, as
   user-owned; never overwrite, revert, or stage unrelated work.
3. Locate the owning module through `configuration.nix` imports, top to bottom.
   Search with `rtk rg` / `rtk rg --files`. Check effective option values rather
   than inferring precedence from import order.
4. On a cold-start investigation, read the memory index below and relevant notes.
   Verify their claims against current code and live state. If memory is missing,
   continue from repository evidence.
5. Before changing installation paths or mutable state outside the Nix store,
   read `system/impermanence.nix` (and `app.json` and `sandbox.nix` in `added-apps/`) and establish
   the persistence requirements.

Project memory index:

```text
/home/abdulrahman/.claude/projects/-home-abdulrahman-system-conf/memory/MEMORY.md
```

## Repository map

| Path | Responsibility |
| --- | --- |
| `configuration.nix` | The PC's imports |
| `hosts/macbook/` | The MacBook: imports, disks, display and keys |
| `system/common.nix` | Settings of both computers: Nix, caches, user, locale |
| `flake.nix`, `flake.lock` | Inputs, substituters, and NixOS configuration |
| `versions.json` | Versions and hashes of the updatable apps in `added-apps/` |
| `specialArgs.nix` | User, host, identity, and LAN constants |
| `hardware-configuration.nix` | Generated hardware configuration |
| `packages.nix` | Native packages and package overrides |
| `services/` | System services, registered in `default.nix` |
| `modules/` | Features such as desktop, gaming, development, and iOS |
| `system/` | Audio, graphics, networking, security, optimization, persistence |
| `terminal/` | Shell, terminal packages, dotfiles, and Ghostty |
| `config/zsh/` | Zsh functions sourced from `terminal/shell.nix` |
| `added-apps/` | Every app and package managed here, one folder each: `pkgs.addedApps.<id>` |
| `modules/nixbox.nix` | Settings of Nixbox, which installs and sandboxes them |

## Implementation rules

- Keep durable configuration in `.nix` files; explain any necessary mutable setup.
- Follow local conventions. Prefer explicit repetition over clever abstractions.
- Use `username` from `specialArgs.nix`; do not hardcode `abdulrahman` in modules.
  Use `users.users.${username}` for user options and packages. Scripts should use
  `$HOME` in the correct user context or Nix-generated paths based on `${username}`.
- Use `system.userActivationScripts` for necessary user activation work. It runs
  as the user with `$HOME`; `system.activationScripts` runs as root.
- Explain non-obvious reasons in comments; do not narrate obvious syntax.
- Run ordinary flake operations without `sudo` to avoid root-owned repository files.

### New files and Git visibility

A new file required by this Git-backed flake must be added to Git before evaluation,
including modules, scripts, and referenced assets. Review it, then stage only the
necessary new paths:

```bash
rtk git add -- path/to/new-file.nix
```

This narrow staging is authorized as part of validation. Do not use `git add .`
or `git add -A`. Existing tracked-file edits do not need staging for Nix builds.
Preserve the user's existing index, and identify newly staged paths in the handoff.

### Impermanence and activation scripts

Root and home roll back on every boot. Writes to `~/.local`, `~/.config`, or other
mutable paths are temporary unless persisted or recreated declaratively.

For each affected path, check `system/impermanence.nix`, persisted ancestors, and
symlink targets. Verify its backing mount with `rtk findmnt -T <path>`; inspect the
nearest existing parent if the path is absent. Establish whether state is disposable,
persisted, or recreated. A live mount alone does not prove durability across boots.

Before editing activation scripts, inspect existing files, directories, ownership,
and ancestor symlinks. Make scripts idempotent on clean and existing installations.
Preserve user data during migrations; do not delete conflicts just to make a script pass.

Evaluation and builds do not execute activation scripts. Keep build success,
script review, and runtime verification distinct in the final report.

## Packages and sandboxing

**Sandbox GUI applications with NixPak by default.** A native GUI package is an
exception when the user requests it or there is a concrete technical reason.
Explain that reason in the change or final summary.

### Sandboxed GUI application

1. Create `added-apps/<id>/app.json`. Use `added-apps/orca-slicer` as the simple
   reference for an app from nixpkgs, `added-apps/filmcraft` for a GitHub release,
   and `added-apps/brave-origin` for tight browser permissions.
2. List presets and shared folders (`Downloads`, `Documents`, …) in `app.json`, so
   that Nixbox shows them. `configDir` and `dataDirs` there are kept across
   reboots, and deleted with the app if the user agrees: folders with projects or
   worlds belong in `sandbox.nix`.
3. Put everything else in `sandbox.nix`. `nix/sandbox/default.nix` in the Nixbox
   checkout describes every argument.
4. Stage required new files, then run the validation below.

Available presets:

```text
network host-network wayland x11 audio microphone gpu usb controller webcam bluetooth kvm
u2f discovery portals notifications systray secrets mpris accounts
```

`nix/sandbox/presets.nix` in the Nixbox checkout says what each preset really grants; read it
before adding one. Use presets first, `homeBinds` for app-specific paths under
the user's home, and `extraPerms` for other app-specific permissions. Use
`pathBinding = "file"` or `"dir"` when access should follow launch arguments.

- The framework is offline by default. Add `network` only when network access
  is needed: it runs through pasta in the app's own namespace, so host loopback
  services and abstract sockets (Xwayland's) stay out of reach. Use
  `host-network` only when the app must reach a host service over localhost
  (Brave does); never list both. An offline app can
  open links on the host only with `portals`.
- Use narrow binds; never bind all of `$HOME`. `homeBinds` entries are
  `$HOME`-relative strings (`"/Downloads"`); `rw` ones are directories and are
  created at launch, as is `~/.config/<configDir>` (`configDir = null` for an
  app that keeps nothing there).
- `persist.directories` / `persist.files` name what the app keeps across reboots
  (`"/.config/foo"`, `$HOME`-relative). They are bound read-write too, so do not
  repeat them in `homeBinds`. A `configDir` set in `sandbox.nix` instead of
  `app.json` is not kept. Prefer
  directories. Do not add these paths to `system/impermanence.nix`: a duplicate
  fails evaluation. Only paths several programs share belong there.
- `separateUser` runs an app as its own system user, so other programs of the
  desktop user cannot read its data (`added-apps/brave-origin`). Data
  goes to `/var/lib/sandboxed/<name>`, already persisted; `adopt.move` takes over
  what the app kept in `$HOME` before. Its user and services are registered
  with the package. It sees
  only the `shared` folders and accepts only links, shared files and
  `allowedArgs`; never allow an option that loads code or opens a debugging
  port. Use the `separate-user-portals` preset with it, in `sandbox.nix`. Read
  `nix/sandbox/separate-user.nix` in the Nixbox checkout first.
- Only an allowlist of environment variables reaches a sandbox. Name extra ones
  in `envPassthrough`; put programs the app calls in `extraPackages` (its `PATH`).
- `audio` only plays. `microphone` is needed to record and for raw ALSA and MIDI devices, and also
  lets the app hear what others play: only for calls and recording.
- `wayland` is a restricted socket: no screen capture, clipboard manager,
  virtual input or layer shell. Do not bind the compositor's own socket.
- Grant `org.freedesktop.portal.*` D-Bus access only when the app uses portals,
  and limit it to what the app requires.
- Investigate Chromium/Electron crashes before changing GPU permissions; do not
  remove `gpu` just to suppress a crash.
- Never work around failures with `--no-sandbox` or `--disable-features=Sandbox`.

### Native or locally packaged application

1. Check that the nixpkgs attribute is the intended software, not merely a matching
   name. Prefer it when suitable.
2. If the attribute represents different software, create a local package instead
   of changing that unrelated package's version.
3. Put it in `added-apps/<id>/package.nix` and use it as `pkgs.addedApps.<id>`. For
   a prebuilt release, add `app.json` and a pin, so that Nixbox installs and
   updates it. Otherwise add it to `users.users.${username}.packages` when it is
   installed natively.
4. Stage required new files, then run the validation below.

For prebuilt releases, use `autoPatchelfHook` for ELF binaries and `makeWrapper`
for runtime environment setup. Prefer system tools such as `pkgs.ffmpeg` when
upstream supports them. Disable self-updaters for Nix-managed packages or explain
why they remain enabled. Include `meta.mainProgram`, `meta.homepage`,
`meta.license`, `meta.platforms`, and `meta.sourceProvenance` for binary releases.

## Validation

Validate the final edits, including new files. Run the smallest relevant check,
then the whole-system build for configuration changes. Avoid redundant builds.

| Change | Required validation |
| --- | --- |
| Documentation only | Scoped whitespace checks and review of the edited text |
| Nix configuration or package | Parse changed Nix files, relevant targeted checks, then the system build |
| Zsh configuration | `zsh -n` on changed scripts, then the system build when deployed by this flake |
| Sandbox framework (in the Nixbox checkout) | Its `sandbox-*` checks and the three runtime probes there; here, update the `nixbox` input, then the system build |
| Activation script | Relevant syntax checks, on-disk state and idempotence review, then the system build |
| Flake input update | Review `flake.lock`, build the system, and inspect the closure diff |

Check both unstaged and staged changes, scoped to task files. Inspect new untracked
documentation directly; do not stage it merely for whitespace validation.

```bash
rtk git diff --check -- path/to/changed-file
rtk git diff --cached --check -- path/to/changed-file
rtk nix-instantiate --parse path/to/changed-file.nix
rtk zsh -n config/zsh/changed-file.zsh
```

For changes to the sandbox framework, run these in the Nixbox checkout, the
checks in parallel. `sandbox-separate-user` is a virtual machine. The probes run
inside a real sandbox, which a build cannot do; they need the graphical session,
not activation:

```bash
rtk nix flake check
rtk nix build .#checks.x86_64-linux.sandbox-runtime-isolation --out-link /tmp/sandbox-probes
/tmp/sandbox-probes/bin/sandbox-isolation-probe --utc-offset="$(date +%z)"
/tmp/sandbox-probes/bin/sandbox-bluetooth-probe --bluetooth
/tmp/sandbox-probes/bin/sandbox-network-probe
```

Before pushing them, try them here with
`--override-input nixbox git+file:///home/abdulrahman/projects/nixbox`.

Whole-system build:

```bash
rtk nix build .#nixosConfigurations.default.config.system.build.toplevel --no-link --no-update-lock-file
```

When package or system closure changes matter, use this build **instead** and
compare only after it succeeds. Use an unused output-link path if
`/tmp/nixos-pending` belongs to other work.

```bash
rtk nix build .#nixosConfigurations.default.config.system.build.toplevel --out-link /tmp/nixos-pending --no-update-lock-file
rtk nvd diff /run/current-system /tmp/nixos-pending
```

This compares against the running system; differences may include previously
unactivated changes. Do not attribute the entire diff to the current task.

Use `--no-update-lock-file` during validation to prevent incidental lock updates.
If an intentional input change requires a lock update, perform it explicitly using
the workflow below, review it, and rerun validation.

Distinguish configuration failures from tool, network, or resource limitations.
Do not weaken sandboxing, change unrelated inputs, or claim success to bypass a failure.

## Flake input updates

Record the baseline and preserve pre-existing `flake.lock` changes. Update only
the requested inputs. Never hand-edit the lock file.

```bash
# One input
rtk nix flake update input-name

# All inputs
rtk nix flake update
```

Use `rtk nix flake lock` to add missing lock entries without intentionally updating
existing inputs. Review the resulting diff, build the system with an output link,
and run `nvd diff` as described above.

If the build fails, diagnose before rolling back. Restore only changes made by this
task from a known baseline; never reset the lock file to `HEAD` when that would
discard the user's earlier changes.

## Machine invariants

- **Hardware:** do not hand-edit `hardware-configuration.nix`. If regeneration is
  needed for the task, use `nixos-generate-config` and review its output.
- **Compatibility baseline:** `system.stateVersion` records installation
  compatibility, not the current NixOS release. Do not bump it during routine upgrades.
- **Binary caches:** `system/common.nix` forces `nix.settings.substituters` with
  `lib.mkForce`; add substituters there or they may be dropped. Preserve existing
  caches in both `flake.nix` and `system/common.nix`.
- **Agenix:** the PC decrypts with `/persist/root/.ssh/agenix_ed25519`, a key that only root
  can read and that is used for nothing else. Keep it the only one in `age.identityPaths`. Never add a
  key under `/home`: home mounts too late for early decryption, and every program of
  the desktop user could decrypt the secrets. `os secret` reads the root key with `sudo`.
  The root key must be manually provisioned and available at the required boot stage.
- **Secrets:** never commit plaintext secrets or private keys, include their
  contents in logs, or interpolate them into Nix expressions or store outputs.
- **Nix store:** never hand-edit files under `/nix/store`.

## Diagnostics and known pitfalls

Use focused searches and effective option values:

```bash
rtk rg --type nix 'term' .
rtk rg 'term' config/zsh
rtk nix eval --json .#nixosConfigurations.default.config.option.path --no-update-lock-file
```

For a failed derivation, use its actual store path:

```bash
rtk nix log /nix/store/hash-name.drv
```

Inspect running-system failures only when relevant. These checks describe the
activated system, not an unactivated build:

```bash
rtk systemctl --failed --no-pager
rtk journalctl --user -b -p err --no-pager
rtk coredumpctl list COREDUMP_COMM=binary --since '1h ago'
```

Confirm these diagnostic leads against the current failure before applying a workaround.

| Symptom or area | Check |
| --- | --- |
| Empty `/run/agenix/*`; credential-dependent services fail with `status=243` | The early-boot root key may be missing or unavailable. Verify its presence and boot availability without exposing its contents. |
| Systemd service cannot mount a FUSE filesystem | Include `/run/wrappers/bin` on the service's `PATH` so it uses the NixOS `fusermount3` wrapper. |
| Brave nightly crashes with a file-upload clipboard URI containing Unicode path characters | Use `copy()` from `config/zsh/common.zsh`; it stages ASCII-safe names under `~/Downloads/.copy-stage/`. |
| Zsh `read` breaks after backgrounding | Keep monitor mode enabled; use `&!` to suppress job notifications instead of `NO_MONITOR`. |
| niri uses over 1 GB, or programs start slowly | NVIDIA driver leak, worked around in `modules/desktop.nix`. The comment there says how to check whether it is fixed upstream and what to remove then. |
| Unrelated coredump noise | Filter by the affected binary. This machine has a known PulseAudio SIGSYS loop. |

## Handoff

Review final status and task diffs, including staged files. Report:

- Changes and reasons, including native GUI exceptions and persistence impact.
- Checks passed, failed, or blocked, distinguishing build and runtime validation.
- Which new files were staged for flake visibility.
- Whether activation occurred and any remaining action for the user.

Suggest activation for a configuration change only after the whole-system build
passes for the final edits. If activation was already explicitly requested, proceed
within that authorization after validation; otherwise leave it to the user.
