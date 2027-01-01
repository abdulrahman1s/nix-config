{ lib, coreutils, godot, symlinkJoin, writeShellScript }:

let
  # Godot keeps its editor settings per minor version.
  settingsVersion = lib.versions.majorMinor godot.version;

  # The project manager's default folder for new projects is $HOME, which in
  # its sandbox is temporary: a project created there is lost on exit.
  # Point it at ~/Godot until the user picks another folder in the settings.
  launcher = writeShellScript "godot" ''
    settings="$HOME/.config/godot/editor_settings-${settingsVersion}.tres"
    if [ ! -e "$settings" ]; then
      ${coreutils}/bin/mkdir -p "$HOME/Godot"
      printf '%s\n' \
        '[gd_resource type="EditorSettings" format=3]' \
        "" \
        '[resource]' \
        "filesystem/directories/default_project_path = \"$HOME/Godot\"" \
        > "$settings"
    fi
    exec ${godot}/bin/godot "$@"
  '';
in
symlinkJoin {
  name = "godot-${godot.version}";
  paths = [ godot ];
  postBuild = ''
    rm "$out/bin/godot"
    ln -s ${launcher} "$out/bin/godot"
  '';
  inherit (godot) meta;
}
