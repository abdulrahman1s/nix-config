# Ctrl+Alt+Delete: a small window with the five programs that use the most CPU
# time or memory, which can kill them. The program and its module are in
# https://github.com/abdulrahman1s/task-window (checkout ~/projects/task-window).
#
# It runs in session.slice, so it also gets the reserved CPU thread and no swap
# from system/essential-apps.nix. The key is in config/niri/binds.kdl.
{ username, ... }:

{
  programs.task-window = {
    enable = true;
    target = "niri.service";
    # niri draws the window. It has used 300 MB.
    compositor.service = "niri";
    killHelper.user = username; # for Brave and system services
  };
}
