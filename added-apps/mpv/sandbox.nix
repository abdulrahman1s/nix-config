# What app.json cannot say; Nixbox joins the two.
{ ... }:

{
  displayName = null; # the package's own, "mpv Media Player"
  configDir = "mpv"; # not kept across reboots
  pathBinding = "file";
  disableMangoHud = true;
  resourceLimits = {
    cpu = "200%";
    mem = "4G";
  };
  # Static fallbacks for drag-and-drop into an already-running mpv (where
  # mpv gets the path internally, not as a launch arg). For terminal /
  # file-manager launches, pathBinding narrows to the actual file's dir.
  homeBinds.ro = [ "/Videos" "/Music" "/Downloads" ];
}
