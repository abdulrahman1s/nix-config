# The Godot editor; the games it runs are child processes in the same sandbox.
#
# About the presets in app.json: Godot uses X11 on Linux unless its
# prefer-Wayland setting is turned on. `network` is for the Asset Library, export
# templates and online docs, `controller` for gamepad input in running games.
{ pkgs, ... }:

{
  # Godot asks xdg-user-dir for the standard folders at startup.
  extraPackages = [ pkgs.xdg-user-dirs ];
  # Creating or opening a project starts the editor as a new Godot process
  # and quits the project manager, and "Restart editor" does the same.
  # Matched by path: the binary's name is longer than the 15-character
  # process name.
  waitFor = [ "-f" "^${pkgs.godot}/" ];
  # Projects. Not in app.json, whose folders Nixbox offers to delete along with
  # the app.
  persist.directories = [ "/Godot" ];
  homeBinds = {
    rw = [ "/.cache/godot" ]; # thumbnails and import caches
    ro = [ "/Downloads" ]; # importing assets
  };
  extraPerms = {
    # Godot runs commands whose output it reads through popen(), which needs
    # /bin/sh; the sandbox has none.
    bubblewrap.bind.ro = [ [ "${pkgs.bash}/bin/sh" "/bin/sh" ] ];
  };
}
