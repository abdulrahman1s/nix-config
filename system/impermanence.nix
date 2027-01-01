# Ephemeral root + home: both btrfs subvolumes are rolled back to an empty blank
# on every boot; only the paths below survive. Bootstrap (create the `persist`,
# `root-blank`, `home-blank` subvolumes) and the one-time data migration into
# /persist are manual steps — see the project plan before the first switch.
{ lib, config, utils, username, ... }:
let
  inherit (lib) concatStringsSep listToAttrs nameValuePair optionals;

  device = "/dev/disk/by-uuid/ddb4bdb8-c522-4420-ba2d-ace00fc2054b";
  persistRoot = "/persist";
  persistMount = "persist.mount";
  persistCfg = config.environment.persistence.${persistRoot};

  mountOptions = { hideMount, allowTrash, ... }:
    concatStringsSep "," ([
      "bind"
    ] ++ optionals hideMount [
      "x-gvfs-hide"
    ] ++ optionals allowTrash [
      "x-gvfs-trash"
    ]);

  mkPersistMount = { dirPath, persistentStoragePath, ... }@dir: {
    wantedBy = [ "local-fs.target" ];
    before = [ "local-fs.target" ];
    requires = [ persistMount ];
    after = [ persistMount ];
    where = dirPath;
    what = "${persistentStoragePath}${dirPath}";
    unitConfig.DefaultDependencies = false;
    type = "none";
    options = mountOptions dir;
  };

  mkPersistFileService = { filePath, persistentStoragePath, ... }:
    nameValuePair "persist-${utils.escapeSystemdPath "${persistentStoragePath}${filePath}"}" {
      requires = [ persistMount ];
      after = [ persistMount ];
    };

  persistedDirectories =
    persistCfg.directories
    ++ persistCfg.users.${username}.directories;

  persistedFiles =
    persistCfg.files
    ++ persistCfg.users.${username}.files;
in
{
  fileSystems."/persist" = {
    inherit device;
    fsType = "btrfs";
    options = [ "subvol=persist" "compress=zstd:1" "noatime" ];
    neededForBoot = true; # mounted in initrd → agenix identity readable early
  };

  # impermanence requires every filesystem that hosts a persisted path to be
  # available before switch-root. The user persist-list lives under /home, so it
  # must be neededForBoot too. Merges with the /home entry in hardware-configuration.nix.
  fileSystems."/home".neededForBoot = true;

  # Wipe `root` and `home` back to a pristine blank before the real filesystems
  # mount. ARMED: everything not under /persist is destroyed on every boot.
  boot.initrd.systemd.services.rollback = {
    description = "Rollback root and home btrfs subvolumes to a pristine state";
    wantedBy = [ "initrd.target" ];
    after = [ "initrd-root-device.target" ];
    before = [ "sysroot.mount" ];
    unitConfig.DefaultDependencies = "no";
    serviceConfig.Type = "oneshot";
    script = ''
      mkdir -p /btrfs-tmp
      mount -o subvol=/ ${device} /btrfs-tmp
      for sub in root home; do
        btrfs subvolume list -o "/btrfs-tmp/$sub" | cut -f9 -d' ' | while read -r nested; do
          echo "deleting nested subvolume /$nested ..."
          btrfs subvolume delete "/btrfs-tmp/$nested"
        done
        echo "deleting /$sub subvolume ..."
        btrfs subvolume delete "/btrfs-tmp/$sub"
        echo "restoring blank /$sub subvolume ..."
        btrfs subvolume snapshot "/btrfs-tmp/$sub-blank" "/btrfs-tmp/$sub"
      done
      umount /btrfs-tmp
    '';
  };

  systemd.mounts = lib.mkBefore (map mkPersistMount persistedDirectories);

  systemd.services = listToAttrs (map mkPersistFileService persistedFiles);

  # EasyPlay was renamed Zaun (2026-11-18): move its persisted data to the new names once,
  # before the persistent directories are created and mounted. The app cannot move a
  # mount point itself. Remove after the first boot on the new name.
  system.activationScripts.zaunRenamePersist = {
    deps = [ "users" "groups" ];
    text = ''
      for d in .config .local/share .local/state; do
        old="${persistRoot}/home/${username}/$d/easyplay"
        new="${persistRoot}/home/${username}/$d/zaun"
        if [ -d "$old" ] && [ ! -e "$new" ]; then
          mv "$old" "$new"
          echo "zaun: moved $old to $new"
        fi
      done
    '';
  };
  system.activationScripts.createPersistentStorageDirs.deps = [ "zaunRenamePersist" ];
  # Paths the old version stored (the Steam runtime's install) keep resolving.
  systemd.tmpfiles.rules = [
    "L /home/${username}/.config/easyplay - - - - /home/${username}/.config/zaun"
    "L /home/${username}/.local/share/easyplay - - - - /home/${username}/.local/share/zaun"
    "L /home/${username}/.local/state/easyplay - - - - /home/${username}/.local/state/zaun"
  ];

  environment.persistence."/persist" = {
    hideMounts = true;

    directories = [
      # System identity / nixos state (CRITICAL: stable uid/gid maps)
      "/var/lib/nixos"
      "/var/lib/systemd"
      # Networking
      "/etc/NetworkManager/system-connections"
      "/etc/coolercontrol" # daemon settings and local TLS certificate
      "/var/lib/NetworkManager"
      "/var/lib/cloudflare-warp" # WARP registration and proxy settings
      "/var/lib/tailscale" # node identity and login state
      # Bluetooth pairings
      "/var/lib/bluetooth"
      "/var/lib/coolercontrol" # daemon plugins
      "/var/lib/OpenRGB" # device detection and server settings
      "/var/lib/clef-watch" # what is normal for this computer, so that a reboot does not learn an intruder as normal
      "/var/lib/idle-update" # prefetch state: pending marker (resume after reboot), rev and status for `os upgrade`, next-check time
      # Containers / virtualisation
      "/var/lib/docker"
      "/var/lib/containers"
      "/var/lib/libvirt"
      "/var/lib/minepanel" # panel database, Minecraft servers, worlds, and backups
      # Journal
      "/var/log"
    ];

    files = [
      "/etc/machine-id"
      "/etc/remote-control.token"
      # The key for the secrets is intentionally NOT bind-persisted: agenix reads
      # /persist/root/.ssh/agenix_ed25519 directly (age.identityPaths), so the bind is
      # redundant and only collides with the existing key before the wipe.
    ];

    # Home is wiped too — only these user paths survive. REVIEW & EXTEND:
    # anything in /home not listed here is destroyed on every boot. Apps in
    # added-apps/ say themselves what they keep (app.json, and `persist` in
    # sandbox.nix); Nixbox adds that, its own history and /var/lib/sandboxed.
    # Here: everything else, and paths several programs share.
    users.${username} = {
      directories = [
        "system-conf" # the flake repo — explicitly kept
        "AI" # portable public/private personal AI memory
        ".ssh"
        ".cargo"
        ".rustup"
        {
          directory = ".codex";
          mode = "0700";
        }
        ".symposium" # agent configuration, plugin sources and sync state
        ".claude"
        {
          directory = ".happier"; # Happier credentials, machine key, sessions (modules/happier.nix)
          mode = "0700";
        }
        ".local/bin" # user-installed launchers, including the Blender MCP server
        ".local/share/uv/tools/blender-mcp" # official Blender MCP Python environment
        "projects"
        ".config/blender" # Blender preferences and Blender Lab MCP extension
        {
          directory = ".local/share/brave-cachyos"; # CachyOS Brave profile copy + its own keyring (~/.local/bin/brave-cachyos)
          mode = "0700";
        }
        ".config/lact" # UI settings for the GPU control app
        ".config/openrazer" # remembered Razer device settings
        ".config/openvr" # SteamVR runtime paths
        {
          directory = ".config/zaun"; # preferences (Zaun, formerly EasyPlay)
          mode = "0700";
        }
        {
          directory = ".local/share/zaun"; # library database, prefixes, runtimes, artwork
          mode = "0700";
        }
        {
          directory = ".local/state/zaun"; # application and session logs, window geometry
          mode = "0700";
        }
        ".local/share/atuin"
        ".local/share/zoxide"
        ".local/share/direnv" # direnv allow/deny decisions must survive home rollback
        ".local/share/rtk" # token savings history and command logs
        {
          directory = ".local/share/vicinae"; # clipboard history and copied data
          mode = "0700";
        }
        ".local/share/nautilus/tags" # file tags and metadata database
        ".local/state/ghostty"
        {
          directory = ".msf4"; # Metasploit history, workspaces, loot (may hold captured credentials), msfdb config
          mode = "0700";
        }
        ".local/state/vicinae" # onboarding completion and telemetry state
        {
          directory = ".local/state/semsearch"; # semantic file search index (modules/semantic-search.nix)
          mode = "0700";
        }
        ".config/kammil" # AI autocomplete: settings (modules/kammil.nix)
        {
          directory = ".local/share/kammil"; # downloaded model, statistics, encrypted typing history
          mode = "0700";
        }
        {
          directory = ".local/state/steam-updates"; # denied games and their real install state (modules/steam-updates.nix)
          mode = "0700";
        }
        ".local/state/wireplumber" # selected audio devices, routes, and stream settings
        ".slim" # services/slim.nix ReadWritePaths
        ".npm-global"
        ".bun"
        "Downloads"
        "Inbox" # AI-assisted universal document inbox
        "Documents" # organized receipts, invoices, and personal documents
        "Books"
        "Pictures"
        "Local"
        "Games"
        "old-Github"
        # ~/Github is a github-fs FUSE mount — never persist it (re-mounts each boot)
        # ── optional / confirm before relying on the wipe ──
        ".local/share/Steam" # gaming module enabled; large (games, library, login)
        {
          directory = ".local/share/s4mp"; # managed launcher workspace and logs; account data stays in the Sims prefix
          mode = "0700";
        }
        ".steam" # Steam locator symlinks + registry.vdf/token; small, complements Steam above
        ".config/Code"
        {
          directory = ".config/opencode";
          mode = "0700";
        }
        {
          directory = ".local/share/opencode"; # credentials and conversation database
          mode = "0700";
        }
        {
          directory = ".local/state/opencode"; # prompt history and model selection
          mode = "0700";
        }
        ".config/zed"
        ".local/share/zed" # project trust, workspace state, extensions, and agent data
        ".npm"
        ".cache/ghfs"
        ".cache/qsh"
        ".cache/vicinae"
        ".cache/nix"
        ".cache/nvidia" # NVIDIA GLCache (compiled GPU shaders); without it every boot recompiles shaders → first-launch stutter in games/GPU apps on the RTX 5090. Self-invalidates on driver bumps.
        ".cache/fontconfig" # per-user fontconfig cache; skips the fc-cache font rescan that hangs the first font-heavy GUI app for seconds after a wipe. Re-keyed (partially regenerated) when a rebuild changes the font set, but valid across plain reboots.
        ".cache/cliphist" # clipboard history db
        ".local/share/com.pais.handy"

        ".pki" # NSS cert db (client certs)
        ".config/ghfs"
        # ── Desktop/app state the first wipe destroyed; recovered from the
        #    pre-wipe backup snapshot into /persist. Each line notes what broke.
        ".config/dconf" # GTK/GNOME settings — theme, fonts, dark mode (without it nautilus renders light/unreadable)
        ".config/noctalia" # shell: declarative v5 config/palettes plus any hand-installed local config
        {
          directory = ".config/AirPodsTrayApp"; # LibrePods remembered device and feature settings
          mode = "0700";
        }
        ".local/state/noctalia" # shell: GUI overrides, plugin source caches, runtime state
        ".local/share/noctalia" # shell: local v5 plugins
        ".cache/noctalia"
        ".local/share/keyrings" # gnome-keyring secrets — VSCode safe-storage + Brave cookie/login encryption
        ".icons" # icon + cursor themes (McMojave-circle, We10XOS-cursors) referenced by gtk settings.ini
        ".local/share/icons" # additional icon themes (Tela, We10X, …)
        ".vscode" # editor extensions (.config/Code persists settings/state but NOT extensions)
        # ── Credentials / secrets (chosen to keep; same posture as before — already lived in $HOME) ──
        ".config/gh" # GitHub CLI auth token (hosts.yml)
        ".config/rclone" # rclone remotes + tokens (rclone.conf)
        ".aws" # AWS credentials + config
        ".cloudflared" # cloudflared user creds
        ".docker" # docker CLI config / registry auth / contexts
        # .gnupg intentionally NOT persisted: its private-keys-v1.d is owned by a
        # container-namespace uid (100000), unreadable by the login user — even
        # pre-wipe gpg couldn't use those keys. Re-import real keys if GPG is needed.
        ".local/share/applications" # custom .desktop launchers
      ];
      files = [
        # .zshrc is recreated every boot by terminal/shell.nix (touch ~/.zshrc) — not data
        ".zsh_history"
        ".qsh_known"
        ".bash_history"
        ".zsh_secrets"
        ".config/mimeapps.list" # default-app associations (file; apps that rewrite it via atomic-rename may not re-persist edits — re-set if it drifts)
        ".claude.json" # Claude Code oauthAccount + hasCompletedOnboarding (token is in persisted ~/.claude/.credentials.json); without this Claude re-runs sign-up every boot. CLAUDE_CONFIG_DIR does NOT relocate this file.
      ];
    };
  };

  system.userActivationScripts.minecraft-backups.text = ''
    backup_link="$HOME/minecraft-backups"
    backup_target="/var/lib/minepanel/rootless/servers/minecraft/backups"

    if [ -L "$backup_link" ]; then
      ln -sfn "$backup_target" "$backup_link"
    elif [ -e "$backup_link" ]; then
      echo "Not replacing existing $backup_link" >&2
    else
      ln -s "$backup_target" "$backup_link"
    fi
  '';
}
