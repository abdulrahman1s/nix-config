{ lib, pkgs, username, ... }:

let
  themePath = "${pkgs.adw-gtk3}/share/themes/adw-gtk3-dark";
  configRoot = ../config;
  repoRoot = "/home/${username}/system-conf";
  repoConfigRoot = "${repoRoot}/config";
  rtkSkill = "${repoRoot}/.agents/skills/rtk/SKILL.md";
  intellipawn = pkgs.addedApps.intellipawn;

  relativeConfigPath = path:
    lib.removePrefix "${toString configRoot}/" (toString path);

  repoFiles = builtins.listToAttrs (
    map
      (path:
        let
          relativePath = relativeConfigPath path;
        in
        {
          name = relativePath;
          # Keep the existing live-edit behavior instead of linking to the
          # immutable flake source copied into the Nix store.
          value.source = "${repoConfigRoot}/${relativePath}";
        })
      (lib.filesystem.listFilesRecursive configRoot)
  );

  # For the keys in niri/binds.kdl: one compiled program, which looks at the name
  # it is started by.
  niriPrograms = lib.genAttrs' [
    "cycle-same-app"
    "maximize-window"
    "niri-launch-or-focus"
    "niri-launch-or-focus-webapp"
    "peek-floating-window"
  ] (name: lib.nameValuePair "niri/${name}" {
    source = lib.getExe pkgs.addedApps.niri-launch-or-focus;
    clobber = true;
  });

  themeFiles = {
    "gtk-3.0".type = "directory";
    "gtk-3.0/assets" = {
      source = "${themePath}/gtk-3.0/assets";
      # The old activation script created this as a directory of symlinks.
      clobber = true;
    };
    "gtk-3.0/gtk-dark.css".source = "${themePath}/gtk-3.0/gtk-dark.css";
    "gtk-3.0/thumbnail.png".source = "${themePath}/gtk-3.0/thumbnail.png";

    "gtk-4.0".type = "directory";
    "gtk-4.0/assets" = {
      source = "${themePath}/gtk-4.0/assets";
      # The old activation script created this as a directory of symlinks.
      clobber = true;
    };
    "gtk-4.0/gtk-dark.css".source = "${themePath}/gtk-4.0/gtk-dark.css";
    "gtk-4.0/libadwaita-tweaks.css".source = "${themePath}/gtk-4.0/libadwaita-tweaks.css";
    "gtk-4.0/libadwaita.css".source = "${themePath}/gtk-4.0/libadwaita.css";
  };
in
{
  # Hjem does not remove a link whose source is gone, and then fails on every
  # activation. That happens whenever a file is deleted from config/, as the links
  # point into the repository. Only links that Hjem made are touched; it creates
  # those that are still wanted again.
  systemd.services."hjem-activate@".preStart = ''
    manifest=/var/lib/hjem/manifest-${username}.json
    [ -e "$manifest" ] || exit 0
    ${lib.getExe pkgs.jq} -j '.files[] | select(.type == "symlink" and .source != null)
        | .source, "\u0000", .target, "\u0000"' "$manifest" |
      while IFS= read -r -d "" source && IFS= read -r -d "" target; do
        if [ -L "$target" ] && [ ! -e "$target" ] && [ "$(readlink "$target")" = "$source" ]; then
          echo "Removing the link to a deleted file: $target"
          rm -- "$target"
        fi
      done
  '';

  hjem.users.${username} = {
    clobberFiles = false;
    files = {
      # Hooks run outside interactive shells. Symposium also invokes Cargo,
      # whose rustup-managed binaries are deliberately installed in ~/.cargo.
      ".local/bin/cargo-agents" = {
        source = pkgs.writeShellScript "cargo-agents" ''
          export PATH="/home/${username}/.cargo/bin:$PATH"
          exec "/home/${username}/.cargo/bin/cargo-agents" "$@"
        '';
        clobber = true;
      };
      ".codex/AGENTS.md" = {
        source = rtkSkill;
        clobber = true;
      };
      ".claude/CLAUDE.md" = {
        clobber = true;
        text = ''
          @${rtkSkill}
          # graphify
          - **graphify** (`~/.claude/skills/graphify/SKILL.md`) - any input to knowledge graph. Trigger: `/graphify`
          When the user types `/graphify`, invoke the Skill tool with `skill: "graphify"` before doing anything else.
        '';
      };
    };
    xdg.config.files = themeFiles // repoFiles // niriPrograms // {
      "user-dirs.dirs".text = ''
        XDG_DOCUMENTS_DIR="$HOME/Documents"
        XDG_DOWNLOAD_DIR="$HOME/Downloads"
        XDG_PICTURES_DIR="$HOME/Pictures"
      '';
      "noctalia/plugins/linux-wallpaperengine-controller".type = "delete";
      "opencode/AGENTS.md".source = rtkSkill;
      # Migrate the existing mutable Zed settings into this repository.
      "zed/settings.json" = {
        source = "${repoConfigRoot}/zed/settings.json";
        clobber = true;
      };
    } // lib.optionalAttrs (lib.meta.availableOn pkgs.stdenv.hostPlatform intellipawn) {
      # Keep Pawn Forge's grammar, but use a server that resolves variables. It has no
      # release for ARM.
      "zed/intellipawn".source = "${intellipawn}";
    };
  };
}
